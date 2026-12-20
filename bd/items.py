"""collect: turn a bookmarks response into items.json (skipping video-only posts)."""
import json
import os
import sys
import urllib.parse

from bd import xapi
from bd.token import STATE_FILE, refresh_and_save

VIDEO_TYPES = ("video", "animated_gif")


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


def main() -> int:
    env = os.environ
    access = refresh_and_save(
        env.get("X_CLIENT_ID", ""), env.get("X_CLIENT_SECRET", ""),
        env.get("X_STATE_KEY", ""), env.get("X_REFRESH_TOKEN", ""), STATE_FILE,
    )
    user = xapi.me(access)
    data = xapi.bookmarks(access, user["id"], 5)
    result = build_items(data)
    os.makedirs("out", exist_ok=True)
    with open("out/items.json", "w") as f:
        json.dump(result, f, indent=2)
    print(f"collected {len(result['items'])} items, skipped {result['skipped_videos']} videos")
    return 0


if __name__ == "__main__":
    sys.exit(main())
