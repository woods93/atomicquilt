#!/usr/bin/env python3
"""Pull Paducah-related candidates from public RSS feeds into data/candidates.json.

Nothing here publishes anything. Candidates wait in review.html until a person
picks a category and approves it in admin.html.

Run:  python3 tools/ingest.py            (live feeds)
      python3 tools/ingest.py --offline tools/sample  (test with saved XML files)
"""
import json, re, sys, os, html, datetime, hashlib, urllib.request, urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def load_feeds():
    """Sources live in data/sources.json (edited from the dashboard). filter: none | loose | strict."""
    try: srcs = json.load(open(os.path.join(ROOT, "data", "sources.json")))["sources"]
    except Exception: srcs = []
    return [(x["name"], x["url"], x.get("filter", "loose"), x.get("label", x["name"]), x["id"])
            for x in srcs if x.get("on", True) and x.get("type", "rss") == "rss"]
ATOMIC = re.compile(r"paducah gaseous|gaseous diffusion|pgdp|uranium|enrichment|general matter|global laser|silex|"
                    r"nuclear|radioactiv|radiation|depleted|portsmouth paducah|energy hub|environmental management|"
                    r"cleanup advisory|citizens advisory|centrus|urenco|orano|haleu|nuclear fuel|fuel cycle|\bGLE\b", re.I)
SKIP_TITLE = re.compile(r"sunshine act|instrument approach|takeoff minimums|airworthiness", re.I)
PADUCAH_OR_KY = re.compile(r"paducah|mccracken|western kentucky|jackson purchase|kentucky", re.I)
LOCAL = re.compile(r"paducah|mccracken|atomic city|jackson purchase", re.I)
OWN_FEEDS = [("The Mimeograph", "https://themimeograph.com/dispatches/feed.xml", "themimeograph.com")]
OWN_CATS = {"now", "cleanup", "history", "workers", "research"}
UA = {"User-Agent": "AtomicQuiltBot/1.0 (+https://atomicquilt.com; headline review list only)"}

def clean(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(s))).strip()

def parse_date(s):
    if not s: return ""
    try: return parsedate_to_datetime(s).astimezone(datetime.timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        m = re.match(r"(\d{4}-\d{2}-\d{2})", s.strip())
        return m.group(1) if m else ""

def items(xml_bytes):
    root = ET.fromstring(xml_bytes)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for it in root.iter("item"):
        yield (re.sub(r"\s+-\s+The Paducah Sun$", "", clean(it.findtext("title"))), (it.findtext("link") or "").strip(),
               clean(it.findtext("description")), parse_date(it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date")))
    for en in root.findall("a:entry", ns):
        link = en.find("a:link", ns)
        yield (clean(en.findtext("a:title", namespaces=ns)), (link.get("href") if link is not None else ""),
               clean(en.findtext("a:summary", namespaces=ns)), parse_date(en.findtext("a:updated", namespaces=ns)))

def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()

GENERIC_IMG = re.compile(r"fallback|placeholder|logo|banner|site[-_]?image|default[-_]?(image|og|share)|open_graph_site|sprite|favicon|social[-_]?share", re.I)
IMG_META = re.compile(r"<meta\b[^>]*>", re.I)
def _attr(tag, name):
    m = re.search(name + r"\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", tag, re.I)
    return html.unescape(m.group(1) or m.group(2)) if m else ""

def page_image(url):
    """The picture a publisher asks sites to show with a shared link (og:image / twitter:image)."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; AtomicQuiltBot/1.0; +https://atomicquilt.com)"})
    with urllib.request.urlopen(req, timeout=12) as r:
        final = r.geturl(); page = r.read(400000).decode("utf-8", "ignore")
    if "google.com" in urllib.parse.urlparse(final).netloc: return ""
    found = {}
    for tag in IMG_META.findall(page):
        key = (_attr(tag, "property") or _attr(tag, "name")).lower()
        if key in ("og:image", "og:image:secure_url", "twitter:image", "twitter:image:src") and key not in found:
            found[key] = _attr(tag, "content").strip()
    for key in ("og:image:secure_url", "og:image", "twitter:image", "twitter:image:src"):
        v = found.get(key)
        if v:
            v = urllib.parse.urljoin(final, v)
            if GENERIC_IMG.search(v): continue   # site logos, banners and blank fallback tiles are not story pictures
            if re.match(r"^https://[^\s\"'<>]{4,500}$", v): return v
    return ""

def real_url(url):
    """Google News links wrap the publisher's address; unwrap them (needs the googlenewsdecoder package).
    Returns (address, reason_if_empty)."""
    if "news.google.com" not in url: return url, ""
    try:
        from googlenewsdecoder import gnewsdecoder
    except Exception as e:
        return "", f"googlenewsdecoder not importable ({type(e).__name__}: {e})"[:140]
    try:
        d = gnewsdecoder(url, interval=1)
        if (d.get("success") or d.get("status")) and d.get("decoded_url"): return d["decoded_url"], ""
        return "", ("decoder said: " + str(d.get("message", d)))[:140]
    except Exception as e:
        return "", f"decoder error {type(e).__name__}: {e}"[:140]

def add_pictures(items, limit=60):
    """Fill in img/imgcredit on candidates that lack them. Never fatal: a failure just leaves the quilt art."""
    tried = 0
    # direct publisher links first: they are cheap and reliable, Google News ones are slower
    items = sorted(items, key=lambda i: "news.google.com" in i["url"])
    for i in items:
        if i.get("img") or i.get("imgtry", 0) >= 3: continue
        if tried >= limit: break
        tried += 1
        img = ""; why = ""
        try:
            target, why = real_url(i["url"])
            if not target: why = why or "could not unwrap Google News link"
            else:
                img = page_image(target)
                if not img: why = "page has no usable og:image/twitter:image (" + urllib.parse.urlparse(target).netloc + ")"
        except Exception as e:
            why = f"{type(e).__name__}: {e}"[:140]
        if img:
            host = urllib.parse.urlparse(target).netloc.lower().removeprefix("www.")
            i["img"] = img; i["pageurl"] = target; i.pop("imgerr", None)
            # credit the outlet itself, not the aggregator that handed us the link
            i["imgcredit"] = host if "google" in i.get("src", "").lower() else i.get("src", host)
        else: i["imgtry"] = i.get("imgtry", 0) + 1; i["imgerr"] = why
    return tried

def known_urls():
    seen = set()
    try:
        seen |= {i["url"] for i in json.load(open(os.path.join(ROOT, "data", "stories.json")))["items"]}
    except FileNotFoundError: pass
    try:
        seen |= set(json.load(open(os.path.join(ROOT, "data", "dismissed.json"))))
    except (FileNotFoundError, ValueError): pass
    return seen

def own_items(xml_bytes):
    """Items tagged <category>quilt:CAT</category> in our own feeds publish without review."""
    root = ET.fromstring(xml_bytes)
    for it in root.iter("item"):
        cat = next((c.text.split(":", 1)[1].strip() for c in it.findall("category")
                    if (c.text or "").startswith("quilt:")), None)
        if cat in OWN_CATS:
            yield {"cat": cat, "title": clean(it.findtext("title")), "url": (it.findtext("link") or "").strip(),
                   "date": parse_date(it.findtext("pubDate")), "blurb": clean(it.findtext("description")), "own": 1}

def update_own(offline):
    seen = {i["url"] for i in json.load(open(os.path.join(ROOT, "data", "stories.json")))["items"]}
    path = os.path.join(ROOT, "data", "own.json"); items_out = []; report = []
    for name, url, label in OWN_FEEDS:
        try:
            data = open(os.path.join(offline, re.sub(r"\W+", "_", name) + "_own.xml"), "rb").read() if offline else fetch(url)
            n = 0
            for it in own_items(data):
                if it["url"] in seen: continue
                it["src"] = label; items_out.append(it); n += 1
            report.append(f"{name} (ours): {n} item(s) tagged for the feed")
        except Exception as e:
            report.append(f"{name} (ours): FAILED ({type(e).__name__}: {e})")
            try: items_out = json.load(open(path)).get("items", [])   # keep what we had
            except Exception: pass
    json.dump({"items": items_out}, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    return report

def main():
    offline = sys.argv[2] if len(sys.argv) > 2 and sys.argv[1] == "--offline" else None
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    seen = known_urls(); out = []; report = []
    report += update_own(offline)
    health = {}
    for name, url, filt, label, sid in load_feeds():
        try:
            if offline:
                data = open(os.path.join(offline, re.sub(r"\W+", "_", name) + ".xml"), "rb").read()
            else:
                data = fetch(url)
            n = 0; total = 0
            for title, link, desc, date in items(data):
                total += 1
                if not title or not link or link in seen or SKIP_TITLE.search(title): continue
                if "news.google.com" in url: desc = ""   # Google's description only repeats the title and outlet
                text = f"{title} {desc}"
                # loose: anything atomic OR plainly local. strict: atomic AND Kentucky. none: everything.
                if filt == "loose" and not (ATOMIC.search(text) or LOCAL.search(text)): continue
                if filt == "atomic" and not ATOMIC.search(text): continue
                if filt == "strict" and not (ATOMIC.search(text) and PADUCAH_OR_KY.search(text)): continue
                out.append({"id": hashlib.sha1(link.encode()).hexdigest()[:10], "title": title, "url": link, "src": label,
                            "date": date, "snippet": desc[:240], "feed": name}); n += 1
            report.append(f"{name}: {n} candidate(s) of {total} in feed")
            health[sid] = {"ok": True, "fetched": total, "kept": n, "at": now}
        except Exception as e:
            report.append(f"{name}: FAILED ({type(e).__name__}: {e})")
            health[sid] = {"ok": False, "error": f"{type(e).__name__}: {e}", "at": now}
    # keep older undismissed candidates for 30 days so they do not vanish before review
    path = os.path.join(ROOT, "data", "candidates.json")
    try: old = json.load(open(path)).get("items", [])
    except (FileNotFoundError, ValueError): old = []
    # Google News and similar feeds hand back months of back-catalog every run; keep the inbox to recent items.
    # Anything with a publish draft (e.g. a research piece) is exempt so it does not vanish before review.
    try: _dr = json.load(open(os.path.join(ROOT, "data", "drafts.json")))
    except (FileNotFoundError, ValueError): _dr = {}
    _fresh = (datetime.date.today() - datetime.timedelta(days=45)).isoformat()
    out = [i for i in out if (i.get("date") or "9999") >= _fresh
           or _dr.get(hashlib.sha1(i["url"].encode()).hexdigest()[:10], {}).get("action") == "publish"]
    _u = set(); out = [i for i in out if not (i["url"] in _u or _u.add(i["url"]))]
    _prev = {i["url"]: i for i in old}
    for i in out:
        p = _prev.get(i["url"])
        if p:
            for k in ("img", "imgcredit", "imgtry", "imgerr", "pageurl"):
                if k in p and k not in i: i[k] = p[k]
    have = {i["url"] for i in out}
    cutoff = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
    for i in old:
        if i["url"] not in have and i["url"] not in seen and (i.get("date") or "9999") >= cutoff and not SKIP_TITLE.search(i["title"]) and (True):
            out.append(i)
    for i in out: i.setdefault("id", hashlib.sha1(i["url"].encode()).hexdigest()[:10])
    out.sort(key=lambda i: i.get("date") or "", reverse=True)
    if not offline:
        try: report.append(f"Pictures: looked up {add_pictures(out[:80])} candidate(s)")
        except Exception as e: report.append(f"Pictures: FAILED ({type(e).__name__}: {e})")
        try:   # same lookup for stories already published (keeps them filled in if they predate picture support)
            sp = os.path.join(ROOT, "data", "stories.json"); sj = json.load(open(sp)); before = json.dumps(sj, sort_keys=True)
            n = add_pictures(sj["items"], limit=40)
            if json.dumps(sj, sort_keys=True) != before:
                json.dump(sj, open(sp, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
            report.append(f"Pictures (published stories): looked up {n}")
        except Exception as e: report.append(f"Pictures (published stories): FAILED ({type(e).__name__}: {e})")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump({"updated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
               "report": report, "items": out[:80]}, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    json.dump({"updated": now, "feeds": health}, open(os.path.join(ROOT, "data", "health.json"), "w"), indent=1)
    print("\n".join(report)); print(f"{len(out)} candidate(s) written")

if __name__ == "__main__":
    main()
