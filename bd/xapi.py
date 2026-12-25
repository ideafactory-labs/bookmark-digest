"""Minimal X API client (stdlib only): refresh, me, one page of bookmarks."""
import base64
import json
import urllib.error
import urllib.parse
import urllib.request

TOKEN_URL = "https://api.x.com/2/oauth2/token"
ME_URL = "https://api.x.com/2/users/me"
BOOKMARKS_URL = "https://api.x.com/2/users/{id}/bookmarks"
TWEETS_URL = "https://api.x.com/2/tweets"

BOOKMARK_PARAMS = {
    "tweet.fields": "created_at,author_id,conversation_id,note_tweet,entities,attachments,referenced_tweets",
    "expansions": "author_id,referenced_tweets.id,attachments.media_keys",
    "user.fields": "username",
    "media.fields": "type,url,alt_text",
}


def _send(req: urllib.request.Request) -> dict:
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def refresh(client_id: str, client_secret: str, refresh_token: str) -> dict:
    """Trade a refresh token for new tokens. The old refresh token is then dead."""
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    body = urllib.parse.urlencode(
        {"grant_type": "refresh_token", "refresh_token": refresh_token}
    ).encode()
    req = urllib.request.Request(
        TOKEN_URL,
        data=body,
        headers={
            "Authorization": "Basic " + basic,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    tokens = _send(req)
    if "access_token" not in tokens or "refresh_token" not in tokens:
        raise RuntimeError("token response lacked access_token or refresh_token")
    return tokens


def _get(url: str, access_token: str) -> dict:
    return _send(urllib.request.Request(url, headers={"Authorization": "Bearer " + access_token}))


def me(access_token: str) -> dict:
    return _get(ME_URL, access_token)["data"]


def bookmarks(access_token: str, user_id: str, max_results: int = 5,
              pagination_token: str = "") -> dict:
    params = {"max_results": max_results, **BOOKMARK_PARAMS}
    if pagination_token:
        params["pagination_token"] = pagination_token
    q = urllib.parse.urlencode(params)
    return _get(BOOKMARKS_URL.format(id=user_id) + "?" + q, access_token)


def _domain(url: str) -> str:
    return (urllib.parse.urlparse(url).hostname or "").lower().removeprefix("www.")


def _kind(url: str) -> str:
    host = _domain(url)
    path = urllib.parse.urlparse(url).path
    if host in ("youtube.com", "m.youtube.com", "youtu.be"):
        return "youtube"
    if host in ("x.com", "twitter.com"):
        if path.startswith("/i/article"):
            return "x_article"
        return "x_post"
    return "article" if host else "other"


def shape(data: dict) -> list:
    """Summarize each bookmark WITHOUT its text: lengths, link kinds, flags only."""
    out = []
    for t in data.get("data", []):
        full = (t.get("note_tweet") or {}).get("text") or t.get("text", "")
        links = []
        for u in (t.get("entities") or {}).get("urls", []):
            link = u.get("unwound_url") or u.get("expanded_url") or u.get("url") or ""
            if "x.com/" in link and "/photo/" in link:
                continue
            links.append({"domain": _domain(link), "kind": _kind(link)})
        refs = [r.get("type") for r in t.get("referenced_tweets") or []]
        out.append(
            {
                "full_text_length": len(full),
                "long_post": "note_tweet" in t,
                "links": links,
                "media_count": len((t.get("attachments") or {}).get("media_keys", [])),
                "quote_or_reply": [r for r in refs if r in ("quoted", "replied_to")],
                "in_thread": bool(t.get("conversation_id")) and t["conversation_id"] != t.get("id"),
            }
        )
    return out


def lookup(access_token: str, ids: list) -> dict:
    """Look up posts by id (at most 100), asking also for X Article content. If X
    rejects the `article` field (HTTP 400), retry without it rather than fail."""
    ids = [i for i in ids if str(i).isdigit()][:100]
    if not ids:
        return {"data": [], "includes": {}}
    base = dict(BOOKMARK_PARAMS, ids=",".join(ids))
    try:
        params = dict(base, **{"tweet.fields": base["tweet.fields"] + ",article"})
        return _get(TWEETS_URL + "?" + urllib.parse.urlencode(params), access_token)
    except urllib.error.HTTPError as e:
        if e.code != 400:
            raise
        return _get(TWEETS_URL + "?" + urllib.parse.urlencode(base), access_token)


def article_text(tweet: dict) -> str:
    """Best text from a post's `article` field. Its exact shape is not documented to
    us, so take the title plus the longest string found anywhere inside it."""
    art = tweet.get("article")
    if not isinstance(art, dict):
        return ""
    strings = []

    def walk(v):
        if isinstance(v, str):
            strings.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk({k: v for k, v in art.items() if k != "title"})
    body = max(strings, key=len) if strings else ""
    title = art.get("title") if isinstance(art.get("title"), str) else ""
    return "\n\n".join(x for x in (title, body) if x).strip()

