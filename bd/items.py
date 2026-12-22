"""collect: find bookmarks not digested yet and turn them into items.json.

First run: the newest FIRST_RUN bookmarks. After that: page from the newest, PAGE at a
time, and stop at the first bookmark already seen, so a quiet day reads one small page.
Video-only bookmarks are skipped but still marked seen once the run is published."""
import json
import os
import sys
import urllib.parse

from bd import seen, xapi
from bd.token import STATE_FILE, refresh_and_save

VIDEO_TYPES = ("video", "animated_gif")
FIRST_RUN = 10   # the first run digests only the newest 10, no backfill
PAGE = 5         # X bills per bookmark returned, so a quiet day reads just 5
MAX_NEW = 50     # never digest more than this in one run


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
    users = {u["id"]: u.get("username", "") for u in (data.get("includes") or {}).get("users", [])}
    media = {m["media_key"]: m.get("type") for m in (data.get("includes") or {}).get("media", [])}
    items, skipped = [], 0
    for t in data.get("data", [])[:limit]:
        kinds = [(l, xapi._kind(l)) for l in _links(t)]
        external = [l for l, k in kinds if k == "article"]
        has_youtube = any(k == "youtube" for _, k in kinds)
        keys = (t.get("attachments") or {}).get("media_keys", [])
        has_native_video = any(media.get(k) in VIDEO_TYPES for k in keys)
        if not external and (has_youtube or has_native_video):
            skipped += 1
            continue
        user = users.get(t.get("author_id"), "")
        items.append(
            {
                "id": t["id"],
                "author": user,
                "created_at": t.get("created_at", ""),
                "text": (t.get("note_tweet") or {}).get("text") or t.get("text", ""),
                "url": f"https://x.com/{urllib.parse.quote(user)}/status/{t['id']}" if user else f"https://x.com/i/status/{t['id']}",
                "links": external,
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
    record = seen.load(key)
    user_id = record.get("user_id") or xapi.me(access)["id"]
    first_run = not record["initialized"]
    resp = collect_new(
        lambda n, tok: xapi.bookmarks(access, user_id, n, tok),
        set(record["seen"]), first_run,
    )
    result = build_items(resp, limit=MAX_NEW)
    pending = {"user_id": user_id, "ids": [t["id"] for t in resp["data"]]}
    os.makedirs("out", exist_ok=True)
    with open("out/items.json", "w") as f:
        json.dump(result, f, indent=2)
    with open("out/pending.json", "w") as f:
        json.dump(pending, f)
    n_items, n_new = len(result["items"]), len(pending["ids"])
    print(f"{'first run: ' if first_run else ''}{n_new} new bookmark(s): "
          f"{n_items} to digest, {result['skipped_videos']} video-only skipped")
    _output(has_items=str(n_items > 0).lower(), has_pending=str(n_new > 0).lower())
    return 0


if __name__ == "__main__":
    sys.exit(main())
