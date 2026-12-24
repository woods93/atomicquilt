#!/usr/bin/env python3
"""Apply dashboard decisions to the data files.

Input JSON (file path argument or stdin):
{"by": "Steve", "publish": [{"id": "...", "cat": "now", "blurb": "...", "title": "(optional edit)", "big": 0}],
 "dismiss": ["id", ...], "unpublish": ["story id", ...]}
Publishing moves a candidate into data/stories.json (newest first); dismissing adds its URL to data/dismissed.json.
"""
import json, sys, os, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATS = {"now", "cleanup", "history", "workers", "research"}
def load(n, default):
    try: return json.load(open(os.path.join(ROOT, "data", n)))
    except Exception: return default
def save(n, d): json.dump(d, open(os.path.join(ROOT, "data", n), "w", encoding="utf-8"), indent=1, ensure_ascii=False)

def apply(dec):
    cands = {c["id"]: c for c in load("candidates.json", {"items": []})["items"] if "id" in c}
    stories = load("stories.json", {"items": []}); dism = load("dismissed.json", [])
    who = dec.get("by", "unknown"); today = datetime.date.today().isoformat(); log = []
    nid = max([int(s["id"][1:]) for s in stories["items"] if s.get("id", "")[1:].isdigit()] + [0])
    for p in dec.get("publish", []):
        c = cands.get(p["id"])
        if not c or p.get("cat") not in CATS: log.append(f"skip publish {p.get('id')}"); continue
        if any(s["url"] == c["url"] for s in stories["items"]): continue
        nid += 1
        e = {"cat": p["cat"], "title": p.get("title") or c["title"], "url": c["url"], "src": c["src"], "date": c.get("date") or today,
             "blurb": (p.get("blurb") or "").strip(), "id": f"s{nid:03d}", "published_by": who, "published_at": today}
        if p.get("big"): e["big"] = 1
        stories["items"].insert(0, e); log.append(f"published {e['id']} {e['title'][:50]}")
    for i in dec.get("dismiss", []):
        c = cands.get(i)
        if c and c["url"] not in dism: dism.append(c["url"]); log.append(f"dismissed {i}")
    for sid in dec.get("unpublish", []):
        n = len(stories["items"]); stories["items"] = [s for s in stories["items"] if s.get("id") != sid]
        if len(stories["items"]) < n: log.append(f"unpublished {sid}")
    for e in dec.get("edit", []):
        for s in stories["items"]:
            if s.get("id") == e.get("id"):
                for k in ("title", "blurb", "cat"):
                    if k in e and (k != "cat" or e[k] in CATS): s[k] = e[k]
                log.append(f"edited {s['id']}")
    stories["updated"] = today
    save("stories.json", stories); save("dismissed.json", dism)
    # drop decided candidates
    cf = load("candidates.json", {"items": []}); done = {p["id"] for p in dec.get("publish", [])} | set(dec.get("dismiss", []))
    cf["items"] = [c for c in cf["items"] if c.get("id") not in done]; save("candidates.json", cf)
    return log

if __name__ == "__main__":
    dec = json.load(open(sys.argv[1]) if len(sys.argv) > 1 else sys.stdin)
    print("\n".join(apply(dec)) or "nothing to do")
