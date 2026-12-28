"""Checks every source in sources.csv and writes public/index.html."""
import csv, json, os, re, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit, quote_plus
import requests, feedparser
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (compatible; PersonalNewsMonitor/1.0)"}
NOW = int(time.time())

# Known feeds for topic pages
FEEDS = {"Guardian Australia": "https://www.theguardian.com/australia-news/australian-politics/rss"}
POLITICS = "(politics OR parliament OR government OR election)"

def topic(src):
    """Extra words that keep the Google News backup on topic for general outlets."""
    if src["category"] == "International Media" or src["name"] == "World Socialist Website":
        return "Australia"
    if src["category"] == "Mainstream & National Media":
        return POLITICS
    return ""

def get(url):
    r = requests.get(url, headers=UA, timeout=25)
    r.raise_for_status()
    return r

def from_feed(url):
    out = []
    for e in feedparser.parse(get(url).content).entries[:30]:
        t = e.get("published_parsed") or e.get("updated_parsed")
        if e.get("link") and e.get("title"):
            d = int(datetime(*t[:6], tzinfo=timezone.utc).timestamp()) if t else None
            out.append((e.title, e.link, d))
    return out

def from_page(soup, base, selector):
    if not selector:
        for tag in soup(["nav", "footer", "aside"]):
            tag.decompose()
    host = urlsplit(base).netloc.removeprefix("www.")
    out, seen = [], set()
    for a in soup.select(selector or "a[href]"):
        title = " ".join(a.get_text(" ", strip=True).split())
        link = urljoin(base, a.get("href", "")).split("#")[0]
        more = title.lower().startswith("read more")
        if more:  # the headline is the nearest heading above the link
            head = a.find_previous(["h1", "h2", "h3", "h4"])
            if head:
                title = " ".join(head.get_text(" ", strip=True).split())
        elif len(title) < 30:
            box = a.find_parent(["article", "li"])
            head = box.find(["h1", "h2", "h3", "h4"]) if box else None
            if head:
                title = " ".join(head.get_text(" ", strip=True).split())
        p = urlsplit(link)
        if link in seen or link.rstrip("/") == base.rstrip("/") or not p.scheme.startswith("http"):
            continue
        # Without a selector, keep only links that look like articles
        if not selector and (p.netloc.removeprefix("www.") != host or (not more and (len(title) < 30
                             or len(title.split()) < 5)) or not re.search(r"\d|[-_]|\.pdf", p.path)):
            continue
        seen.add(link)
        out.append((title[:220], link, None))
    return out[:30]

def check(src):
    url, feed, sel = src["url"], src["feed"].strip() or FEEDS.get(src["name"], ""), src["selector"].strip()
    try:
        if feed:
            return src, from_feed(feed), "feed"
        soup = BeautifulSoup(get(url).text, "html.parser")
        link = soup.find("link", type=re.compile("rss|atom"))
        # A site-wide feed would be wrong for a topic page, so only use it on home pages
        if not sel and link and link.get("href") and urlsplit(url).path in ("", "/"):
            items = from_feed(urljoin(url, link["href"]))
            if items:
                return src, items, "feed"
        items = from_page(soup, url, sel)
        if items:
            return src, items, "page"
    except Exception as e:
        print(src["name"], "direct failed:", e)
    host = urlsplit(url).netloc.removeprefix("www.")
    for days in (7, 30):  # Google News search limited to the site
        try:
            q = quote_plus(f"site:{host} {topic(src)} when:{days}d")
            items = from_feed(f"https://news.google.com/rss/search?q={q}&hl=en-AU&gl=AU&ceid=AU:en")
            if items:
                return src, items, "google"
        except Exception as e:
            print(src["name"], "Google News failed:", e)
    for path in ("feed/", "rss.xml"):  # Common feed addresses
        try:
            items = from_feed(urljoin(url, "/" + path))
            if items:
                return src, items, "feed"
        except Exception:
            pass
    return src, [], "failed"

def main():
    sources = list(csv.DictReader(open("sources.csv", encoding="utf-8-sig")))
    state = json.load(open("seen.json")) if os.path.exists("seen.json") else {"items": {}, "known": []}
    items, known, status = state["items"], set(state["known"]), []
    with ThreadPoolExecutor(8) as pool:
        for src, found, how in pool.map(check, sources):
            name = src["name"]
            status.append([name, src["url"], how, len(found)])
            for title, link, date in found:
                old = items.get(link)
                # First check of a source is the baseline: undated posts are not "new"
                first = old["first"] if old else (NOW if name in known else None)
                items[link] = {"title": title, "source": name, "cat": src["category"],
                               "date": date, "first": first, "last": NOW}
            if found:
                known.add(name)
    items = {k: v for k, v in items.items() if NOW - v["last"] < 30 * 86400}
    items = {k: v for k, v in items.items()
             if not k.startswith("https://news.google.com") or v["last"] == NOW}
    json.dump({"items": items, "known": sorted(known)}, open("seen.json", "w"))
    rows = sorted(({"url": k, **v, "when": v["date"] or v["first"]} for k, v in items.items()
                   if k.startswith("http")), key=lambda r: r["when"] or 0, reverse=True)[:2500]
    data = json.dumps({"built": NOW, "rows": rows, "status": status}).replace("<", "\\u003c")
    os.makedirs("public", exist_ok=True)
    page = open("template.html", encoding="utf-8").read().replace("__DATA__", data)
    open("public/index.html", "w", encoding="utf-8").write(page)

if __name__ == "__main__":
    main()
