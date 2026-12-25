"""collect: find bookmarks not digested yet and turn them into items.json.

First run: the newest FIRST_RUN bookmarks. After that: page from the newest, PAGE at a
time, and stop at the first bookmark already seen, so a quiet day reads one small page.
Video-only bookmarks are skipped but still marked seen once the run is published."""
import json
import os
import re
import sys
import urllib.parse

from bd import seen, xapi
from bd.token import STATE_FILE, refresh_and_save

VIDEO_TYPES = ("video", "animated_gif")
FIRST_RUN = 10   # the first run digests only the newest 10, no backfill
PAGE = 5         # X bills per bookmark returned, so a quiet day reads just 5
MAX_NEW = 50     # never digest more than this in one run
MAX_IMAGES = 4   # pictures per post handed to Claude
MAX_LINKED = 3   # other X posts looked up per bookmark
STATUS_RE = re.compile(r"/status(?:es)?/(\d+)")


def _links(tweet: dict) -> list:
    out = []
    for u in (tweet.get("entities") or {}).get("urls", []):
        link = u.get("unwound_url") or u.get("expanded_url") or u.get("url") or ""
        if link and link not in out:
            out.append(link)
    return out


def build_items(data: dict, limit: int = 5) -> dict:
    """Returns {"items": [...], "skipped_videos": n}. A bookmark is skipped when its
    only content is a video: a YouTube link, or native X video, and no other
    external link."""
    inc = data.get("includes") or {}
    users = {u["id"]: u.get("username", "") for u in inc.get("users", [])}
    media_all = {m["media_key"]: m for m in inc.get("media", [])}
    media = {k: m.get("type") for k, m in media_all.items()}
    tweets = {t["id"]: t for t in inc.get("tweets", [])}
    items, skipped = [], 0
    for t in data.get("data", [])[:limit]:
        kinds = [(l, xapi._kind(l)) for l in _links(t)]
        external = [l for l, k in kinds if k == "article"]
        has_youtube = any(k == "youtube" for _, k in kinds)
        keys = (t.get("attachments") or {}).get("media_keys", [])
        has_native_video = any(media.get(k) in VIDEO_TYPES for k in keys)
        user = users.get(t.get("author_id"), "")
        images = [media_all[k]["url"] for k in keys
                  if media.get(k) == "photo" and media_all[k].get("url")][:MAX_IMAGES]
        quoted = None
        quoted_ids = []
        for ref in t.get("referenced_tweets") or []:
            if ref.get("type") == "quoted":
                quoted_ids.append(ref.get("id"))
                q = tweets.get(ref.get("id"))
                if q:
                    quoted = {"author": users.get(q.get("author_id"), ""),
                              "text": (q.get("note_tweet") or {}).get("text") or q.get("text", "")}
        linked_ids = []
        for l, k in kinds:
            m = STATUS_RE.search(urllib.parse.urlparse(l).path)
            if (k == "x_post" and m and m.group(1) != t["id"] and m.group(1) not in quoted_ids
                    and "/photo/" not in l and "/video/" not in l and m.group(1) not in linked_ids):
                linked_ids.append(m.group(1))
        has_x_article = any(k == "x_article" for _, k in kinds) or bool(t.get("article"))
        # Skip only when the video IS the content: no article, pictures, quote, linked
        # X post, X Article or long text alongside it.
        other_content = (external or images or quoted or linked_ids or has_x_article
                         or (t.get("note_tweet") or {}).get("text"))
        if (has_youtube or has_native_video) and not other_content:
            skipped += 1
            continue
        items.append(
            {
                "id": t["id"],
                "author": user,
                "created_at": t.get("created_at", ""),
                "text": (t.get("note_tweet") or {}).get("text") or t.get("text", ""),
                "url": f"https://x.com/{urllib.parse.quote(user)}/status/{t['id']}" if user else f"https://x.com/i/status/{t['id']}",
                "links": external,
                "images": images,
                "quoted": quoted,
                "linked_ids": linked_ids[:MAX_LINKED],
                "has_x_article": has_x_article,
                "x_article": xapi.article_text(t) or None,
            }
        )
    return {"items": items, "skipped_videos": skipped}


def collect_new(fetch_page, seen_ids, first_run: bool) -> dict:
    """fetch_page(max_results, pagination_token) -> bookmarks response. Returns one
    merged response holding only bookmarks not seen yet, newest first."""
    data, users, media, token = [], {}, {}, ""
    want = FIRST_RUN if first_run else MAX_NEW
    while len(data) < want:
        resp = fetch_page(PAGE, token)
        hit_seen = False
        for t in resp.get("data", []):
            if not first_run and t["id"] in seen_ids:
                hit_seen = True
                break
            data.append(t)
            if len(data) >= want:
                break
        inc = resp.get("includes") or {}
        users.update({u["id"]: u for u in inc.get("users", [])})
        media.update({m["media_key"]: m for m in inc.get("media", [])})
        token = (resp.get("meta") or {}).get("next_token", "")
        if hit_seen or not token:
            break
    return {"data": data, "includes": {"users": list(users.values()), "media": list(media.values())}}


def enrich(result: dict, lookup) -> int:
    """Fill in what lives on X itself: the text of X Articles (looked up on the bookmark
    itself) and of other X posts a bookmark links to. lookup(ids) -> response. Returns
    the number of posts looked up (each is a paid read)."""
    need_article = [i["id"] for i in result["items"] if i["has_x_article"] and not i["x_article"]]
    linked = [l for i in result["items"] for l in i["linked_ids"]]
    ids = list(dict.fromkeys(need_article + linked))
    if not ids:
        for i in result["items"]:
            i["linked_posts"] = []
        return 0
    resp = lookup(ids)
    users = {u["id"]: u.get("username", "") for u in (resp.get("includes") or {}).get("users", [])}
    got = {t["id"]: t for t in resp.get("data", [])}
    for i in result["items"]:
        if i["id"] in got and not i["x_article"]:
            i["x_article"] = xapi.article_text(got[i["id"]]) or None
        i["linked_posts"] = []
        for lid in i["linked_ids"]:
            t = got.get(lid)
            if t:
                i["linked_posts"].append({
                    "author": users.get(t.get("author_id"), ""),
                    "text": (t.get("note_tweet") or {}).get("text") or t.get("text", ""),
                    "article": xapi.article_text(t) or None})
    return len(ids)


def parse_only_ids(raw: str) -> list:
    """The 'redo these posts' input: comma- or space-separated post ids or post URLs."""
    ids = []
    for part in re.split(r"[\s,]+", raw or ""):
        m = STATUS_RE.search(part) or re.fullmatch(r"(\d{5,25})", part)
        if m and m.group(1) not in ids:
            ids.append(m.group(1))
    return ids[:20]


def _output(**kv) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            for k, v in kv.items():
                f.write(f"{k}={v}\n")


def main() -> int:
    env = os.environ
    key = env.get("X_STATE_KEY", "")
    access = refresh_and_save(
        env.get("X_CLIENT_ID", ""), env.get("X_CLIENT_SECRET", ""),
        key, env.get("X_REFRESH_TOKEN", ""), STATE_FILE,
    )
    only = parse_only_ids(env.get("ONLY_IDS", ""))
    record = seen.load(key)
    if only:
        # Redo specific posts: no bookmark paging, and nothing is marked seen.
        user_id, first_run = record.get("user_id"), False
        resp = xapi.lookup(access, only)
    else:
        user_id = record.get("user_id") or xapi.me(access)["id"]
        first_run = not record["initialized"]
        resp = collect_new(
            lambda n, tok: xapi.bookmarks(access, user_id, n, tok),
            set(record["seen"]), first_run,
        )
    result = build_items(resp, limit=MAX_NEW)
    looked_up = enrich(result, lambda ids: xapi.lookup(access, ids))
    pending = {"user_id": user_id, "ids": [] if only else [t["id"] for t in resp["data"]]}
    os.makedirs("out", exist_ok=True)
    with open("out/items.json", "w") as f:
        json.dump(result, f, indent=2)
    with open("out/pending.json", "w") as f:
        json.dump(pending, f)
    n_items, n_new = len(result["items"]), len(pending["ids"])
    mode = "redo: " if only else ("first run: " if first_run else "")
    print(f"{mode}{len(resp['data'])} post(s): {n_items} to digest, "
          f"{result['skipped_videos']} video-only skipped, {looked_up} X post(s) looked up, "
          f"{sum(len(i['images']) for i in result['items'])} picture(s)")
    _output(has_items=str(n_items > 0).lower(), has_pending=str(n_new > 0).lower())
    return 0


if __name__ == "__main__":
    sys.exit(main())
