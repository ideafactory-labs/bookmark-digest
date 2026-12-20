#!/usr/bin/env python3
"""One-time X authorization for bookmark-digest. Run on your laptop.

Opens X's "Allow" page, catches the redirect on http://localhost:3000/callback,
trades the code for tokens, reads 5 of your bookmarks as a live test, and prints
the REFRESH TOKEN to paste into the
GitHub secret X_REFRESH_TOKEN (environment `x`). Nothing is saved to disk and
nothing is sent anywhere except X.

Needs: Python 3.9+, stdlib only. The app's callback URL in the X console must be
exactly http://localhost:3000/callback, type "Web App, Automated App or Bot".

Usage:  python3 x_authorize.py [path/to/.env]
  Reads the client ID and secret from .env (keys X_CLIENT_ID/CLIENT_ID/client_id and
  X_CLIENT_SECRET/CLIENT_SECRET/client_secret), or asks for them without echoing.
  The refresh token is WRITTEN into that .env as X_REFRESH_TOKEN, never printed, so
  it does not land in terminal scrollback or any chat transcript.
"""
import base64
import getpass
import hashlib
import http.server
import json
import os
import secrets
import sys
import urllib.parse
import urllib.request
import webbrowser

REDIRECT = "http://localhost:3000/callback"
SCOPES = "bookmark.read tweet.read users.read offline.access"
AUTHORIZE = "https://x.com/i/oauth2/authorize"
TOKEN = "https://api.x.com/2/oauth2/token"
ME = "https://api.x.com/2/users/me"
BOOKMARKS = "https://api.x.com/2/users/{id}/bookmarks"


def get(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def test_bookmarks(user_id: str, token: str) -> None:
    """Read 5 bookmarks with everything the pipeline will use, and show what came back."""
    q = urllib.parse.urlencode({
        "max_results": 5,
        "tweet.fields": "created_at,author_id,conversation_id,note_tweet,entities,attachments,referenced_tweets",
        "expansions": "author_id,referenced_tweets.id,attachments.media_keys",
        "user.fields": "username",
        "media.fields": "type,url,alt_text"})
    try:
        data = get(BOOKMARKS.format(id=user_id) + "?" + q, token)
    except urllib.error.HTTPError as e:
        print(f"\nBookmarks test FAILED: HTTP {e.code} {e.read().decode()[:300]}")
        if e.code == 402:
            print("402 means no credits: buy credits in the X console, then run this again.")
        return
    users = {u["id"]: u["username"] for u in data.get("includes", {}).get("users", [])}
    posts = data.get("data", [])
    print(f"\nBookmarks test OK: {len(posts)} bookmarks read.\n")
    for i, t in enumerate(posts, 1):
        full = t.get("note_tweet", {}).get("text") or t["text"]
        flags = []
        if "note_tweet" in t:
            flags.append(f"LONG POST, full text {len(full)} chars")
        if t.get("attachments", {}).get("media_keys"):
            flags.append(f"{len(t['attachments']['media_keys'])} image/video")
        if t.get("referenced_tweets"):
            flags.append("quotes/replies to " + ", ".join(r["type"] for r in t["referenced_tweets"]))
        if t.get("conversation_id") and t["conversation_id"] != t["id"]:
            flags.append("part of a thread")
        print(f"{i}. @{users.get(t.get('author_id'), '?')}  {t.get('created_at', '')[:10]}  [{'; '.join(flags) or 'plain'}]")
        print("   " + " ".join(full.split())[:240] + ("..." if len(full) > 240 else ""))
        for u in t.get("entities", {}).get("urls", []):
            link = u.get("unwound_url") or u.get("expanded_url") or u.get("url")
            if "x.com/" in link and "/photo/" in link:
                continue
            title = u.get("title")
            print(f"   link: {link}" + (f"  ({title})" if title else ""))
        print()


def read_env(path: str) -> dict:
    env = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip().removeprefix("export ").strip()] = v.strip().strip("'\"")
    except FileNotFoundError:
        pass
    return env


def pick(env: dict, *keys: str) -> str:
    return next((env[k] for k in keys if env.get(k)), "")


def save_refresh_token(path: str, token: str) -> None:
    lines = []
    try:
        with open(path, encoding="utf-8") as f:
            lines = [l for l in f.read().splitlines() if not l.startswith("X_REFRESH_TOKEN=")]
    except FileNotFoundError:
        pass
    lines.append("X_REFRESH_TOKEN=" + token)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(path, 0o600)


def main() -> int:
    env_path = sys.argv[1] if len(sys.argv) > 1 else ".env"
    env = read_env(env_path)
    client_id = pick(env, "X_CLIENT_ID", "CLIENT_ID", "client_id") or \
        getpass.getpass("X OAuth 2.0 Client ID: ").strip()
    client_secret = pick(env, "X_CLIENT_SECRET", "CLIENT_SECRET", "client_secret") or \
        getpass.getpass("X OAuth 2.0 Client Secret: ").strip()
    if not client_id or not client_secret:
        print("Both values are needed.")
        return 2

    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = AUTHORIZE + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
        "scope": SCOPES, "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})

    result: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            result.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab and go back to the terminal.")

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("localhost", 3000), Handler)
    print("\nOpening X in your browser. Sign in as the account whose bookmarks you want,")
    print("then click Allow. If no browser opens, visit:\n" + url + "\n")
    webbrowser.open(url)
    while "code" not in result and "error" not in result:
        server.handle_request()
    server.server_close()

    if "error" in result:
        print("X refused:", result.get("error"), result.get("error_description", ""))
        return 1
    if result.get("state") != state:
        print("State mismatch: the redirect did not come from this run. Stopping.")
        return 1

    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    body = urllib.parse.urlencode({
        "grant_type": "authorization_code", "code": result["code"],
        "redirect_uri": REDIRECT, "code_verifier": verifier}).encode()
    req = urllib.request.Request(TOKEN, data=body, headers={
        "Authorization": "Basic " + basic,
        "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            tokens = json.load(r)
    except urllib.error.HTTPError as e:
        print("Token exchange failed:", e.code, e.read().decode()[:500])
        return 1

    granted = tokens.get("scope", "")
    missing = [s for s in SCOPES.split() if s not in granted.split()]
    if missing or "refresh_token" not in tokens:
        print("Missing scopes or refresh token:", missing or "no refresh_token")
        return 1

    # Confirms the token works and shows which account it belongs to (one small read).
    try:
        user = get(ME, tokens["access_token"])["data"]
        print(f"\nAuthorized as @{user['username']} (user id {user['id']}).")
        test_bookmarks(user["id"], tokens["access_token"])
    except urllib.error.HTTPError as e:
        print(f"\nAuthorized, but the account check failed: HTTP {e.code} {e.read().decode()[:300]}")
        if e.code == 402:
            print("402 means no credits: buy credits in the X console, then run this again.")

    save_refresh_token(env_path, tokens["refresh_token"])
    print(f"\nRefresh token saved to {env_path} as X_REFRESH_TOKEN (file mode 600).")
    print("Copy it from there into the GitHub secret X_REFRESH_TOKEN (environment `x`).")
    print("Never paste it into chat. It works once; the pipeline rotates it after.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
