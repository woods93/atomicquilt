#!/usr/bin/env python3
"""Pull Paducah-related candidates from public RSS feeds into data/candidates.json.

Nothing here publishes anything. Candidates wait in review.html until a person
picks a category and copies the entry into feed.js.

Run:  python3 tools/ingest.py            (live feeds)
      python3 tools/ingest.py --offline tools/sample  (test with saved XML files)
"""
import json, re, sys, os, html, datetime, urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FEEDS = [
    # name, url, only_atomic (apply keyword filter), short source label
    ("Federal Register", "https://www.federalregister.gov/api/v1/documents.rss?conditions[term]=Paducah", False, "federalregister.gov"),
    ("Kentucky Lantern", "https://kentuckylantern.com/feed/", True, "kentuckylantern.com"),
    ("WKMS", "https://www.wkms.org/rss.xml", True, "wkms.org"),
    ("Paducah Sun", "https://www.paducahsun.com/search/?f=rss&t=article&c=news&l=50&s=start_time&sd=desc", True, "paducahsun.com"),
]
ATOMIC = re.compile(r"paducah gaseous|gaseous diffusion|pgdp|uranium|enrichment|general matter|global laser|silex|"
                    r"nuclear|radioactiv|radiation|depleted|portsmouth paducah|energy hub|environmental management|"
                    r"cleanup advisory|citizens advisory", re.I)
SKIP_TITLE = re.compile(r"sunshine act|instrument approach|takeoff minimums|airworthiness", re.I)
PADUCAH_OR_KY = re.compile(r"paducah|mccracken|western kentucky|jackson purchase|kentucky", re.I)
OWN_FEEDS = [("The Mimeograph", "https://themimeograph.com/dispatches/feed.xml", "themimeograph.com")]
OWN_CATS = {"now", "cleanup", "history", "workers", "research"}
UA = {"User-Agent": "AtomicQuiltBot/1.0 (+https://atomicquilt.com; headline review list only)"}

def clean(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()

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
        yield (clean(it.findtext("title")), (it.findtext("link") or "").strip(),
               clean(it.findtext("description")), parse_date(it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date")))
    for en in root.findall("a:entry", ns):
        link = en.find("a:link", ns)
        yield (clean(en.findtext("a:title", namespaces=ns)), (link.get("href") if link is not None else ""),
               clean(en.findtext("a:summary", namespaces=ns)), parse_date(en.findtext("a:updated", namespaces=ns)))

def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()

def known_urls():
    seen = set()
    try:
        t = open(os.path.join(ROOT, "feed.js"), encoding="utf-8").read()
        seen |= set(re.findall(r'url:"([^"]+)"', t))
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
    seen = set(re.findall(r'url:"([^"]+)"', open(os.path.join(ROOT, "feed.js"), encoding="utf-8").read()))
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
    seen = known_urls(); out = []; report = []
    report += update_own(offline)
    for name, url, only_atomic, label in FEEDS:
        try:
            if offline:
                data = open(os.path.join(offline, re.sub(r"\W+", "_", name) + ".xml"), "rb").read()
            else:
                data = fetch(url)
            n = 0
            for title, link, desc, date in items(data):
                if not title or not link or link in seen or SKIP_TITLE.search(title): continue
                text = f"{title} {desc}"
                if only_atomic and not (ATOMIC.search(text) and PADUCAH_OR_KY.search(text)): continue
                out.append({"title": title, "url": link, "src": label, "date": date,
                            "snippet": desc[:240], "feed": name}); n += 1
            report.append(f"{name}: {n} candidate(s)")
        except Exception as e:
            report.append(f"{name}: FAILED ({type(e).__name__}: {e})")
    # keep older undismissed candidates for 30 days so they do not vanish before review
    path = os.path.join(ROOT, "data", "candidates.json")
    try: old = json.load(open(path)).get("items", [])
    except (FileNotFoundError, ValueError): old = []
    have = {i["url"] for i in out}
    cutoff = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
    for i in old:
        if i["url"] not in have and i["url"] not in seen and (i.get("date") or "9999") >= cutoff and not SKIP_TITLE.search(i["title"]) and (i["feed"] == "Federal Register" or ATOMIC.search(i["title"] + " " + i.get("snippet", ""))):
            out.append(i)
    out.sort(key=lambda i: i.get("date") or "", reverse=True)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump({"updated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
               "report": report, "items": out[:80]}, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("\n".join(report)); print(f"{len(out)} candidate(s) written")

if __name__ == "__main__":
    main()
