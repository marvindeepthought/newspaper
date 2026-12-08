"""Source spike (TDD section 15): do the feeds and article pages answer
GitHub's hosted runners? Writes a Markdown report and a JSON result.
Never stores article text: only status codes, counts and word counts."""
import json, sys, time, urllib.robotparser
from urllib.parse import urlsplit
import feedparser, httpx, trafilatura, yaml

UA = "NewspaperBot/0.1 (personal news digest; one request per page)"
TIMEOUT = 15
PAGES_PER_FEED = 2

def robots_ok(client, url, cache):
    root = "{0.scheme}://{0.netloc}".format(urlsplit(url))
    if root not in cache:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = client.get(root + "/robots.txt")
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except httpx.HTTPError:
            rp.parse([])
        cache[root] = rp
    return cache[root].can_fetch(UA, url)

def check_feed(client, src, robots):
    res = {"name": src["name"], "topic": src["topic"], "url": src["url"]}
    t = time.monotonic()
    try:
        r = client.get(src["url"])
        res["status"] = r.status_code
        feed = feedparser.parse(r.content)
        res["items"] = len(feed.entries)
        res["items_with_text"] = sum(1 for e in feed.entries if (e.get("summary") or "").strip())
    except httpx.HTTPError as e:
        res["status"], res["items"], res["error"] = None, 0, type(e).__name__
        return res
    finally:
        res["ms"] = int((time.monotonic() - t) * 1000)
    pages = []
    for e in feed.entries[:PAGES_PER_FEED]:
        link = e.get("link")
        if not link:
            continue
        p = {"robots_ok": robots_ok(client, link, robots)}
        if p["robots_ok"]:
            try:
                pr = client.get(link)
                p["status"] = pr.status_code
                text = trafilatura.extract(pr.text) if pr.status_code == 200 else None
                p["words"] = len(text.split()) if text else 0
            except httpx.HTTPError as ex:
                p["status"], p["words"], p["error"] = None, 0, type(ex).__name__
        pages.append(p)
        time.sleep(1)
    res["pages"] = pages
    return res

def verdict(r):
    if r.get("status") != 200 or r.get("items", 0) == 0:
        return "BLOCKED or broken"
    pages = r.get("pages", [])
    if pages and all(p.get("words", 0) < 40 for p in pages):
        return "feed OK, pages blocked or thin (RSS text only)"
    return "OK"

def main(path, out_md, out_json):
    cfg = yaml.safe_load(open(path))
    sources = [(g, s) for g in cfg for s in cfg[g]]
    robots, results = {}, []
    with httpx.Client(headers={"User-Agent": UA}, timeout=TIMEOUT, follow_redirects=True) as c:
        for group, s in sources:
            r = check_feed(c, s, robots)
            r["group"], r["verdict"] = group, verdict(r)
            results.append(r)
    json.dump(results, open(out_json, "w"), indent=2)
    lines = ["# Source spike results", "", "| Group | Source | Feed status | Items | Pages (status, words) | Verdict |", "| --- | --- | --- | --- | --- | --- |"]
    for r in results:
        pages = "; ".join(f"{p.get('status')}, {p.get('words', 0)}" if p.get("robots_ok") else "robots.txt disallows" for p in r.get("pages", [])) or "-"
        lines.append(f"| {r['group']} | {r['name']} | {r.get('status')} | {r.get('items', 0)} | {pages} | {r['verdict']} |")
    blocked = [r["name"] for r in results if r["group"] == "locked" and r["verdict"].startswith("BLOCKED")]
    lines += ["", f"Locked sources blocked: {len(blocked)} {blocked}"]
    open(out_md, "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))

if __name__ == "__main__":
    main(*sys.argv[1:4])
