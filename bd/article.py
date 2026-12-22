"""fetch: add readable article text to each item. Runs with no secrets."""
import json
import socket
import sys
import urllib.error
import urllib.request

MAX_CHARS = 60_000  # ~10,000 words; longer articles are marked truncated
MAX_BYTES = 5_000_000


def extract_article(html: str):
    """Readable text from HTML, uncapped. None if nothing readable."""
    import trafilatura  # imported lazily so the rest works without it

    return trafilatura.extract(html) or None


def download(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (bookmark-digest)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read(MAX_BYTES).decode(r.headers.get_content_charset() or "utf-8", "replace")


def fetch_item(item: dict, get=download) -> dict:
    item = dict(item, article=None, article_error=None, article_url=None, article_truncated=False)
    if not item.get("links"):
        item["article_error"] = "no external link"
        return item
    url = item["links"][0]
    item["article_url"] = url
    try:
        text = extract_article(get(url))
        if text:
            item["article"] = text[:MAX_CHARS]
            item["article_truncated"] = len(text) > MAX_CHARS
        else:
            item["article_error"] = "no readable text"
    except urllib.error.HTTPError as e:
        item["article_error"] = "paywall" if e.code in (401, 402) else "blocked" if e.code in (403, 429) else f"HTTP {e.code}"
    except (socket.timeout, TimeoutError):
        item["article_error"] = "timeout"
    except urllib.error.URLError as e:
        item["article_error"] = "timeout" if isinstance(e.reason, (socket.timeout, TimeoutError)) else "unreachable"
    except Exception as e:  # noqa: BLE001
        item["article_error"] = type(e).__name__
    return item


def main(src="in/items.json", dst="out/items.json") -> int:
    import os

    with open(src) as f:
        data = json.load(f)
    data["items"] = [fetch_item(i) for i in data["items"]]
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "w") as f:
        json.dump(data, f, indent=2)
    for i in data["items"]:
        print(i["id"], ("ok (truncated)" if i["article_truncated"] else "ok") if i["article"] else i["article_error"])
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
