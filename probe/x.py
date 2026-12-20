"""Probe step 1: X only. Proves bookmarks can be read from a runner and the rotating
token kept alive. Never prints a token or any post text."""
import json
import os
import sys
import urllib.error

from bd import state, xapi

STATE_FILE = "state/x.enc"
OUT_FILE = "out/x.json"


def mask(value: str) -> None:
    print(f"::add-mask::{value}", flush=True)


def pick_token(key: str, secret_token: str, path: str = STATE_FILE):
    """Cached token first, then the secret. Returns (token, source)."""
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                return state.decrypt(key, f.read()), "cache"
        except state.WrongKeyError:
            if not secret_token:
                raise
    if not secret_token:
        raise RuntimeError("no cached token and X_REFRESH_TOKEN is empty")
    return secret_token, "secret"


def key_works(key: str) -> bool:
    """True if the state key can encrypt and decrypt a test value."""
    try:
        return state.decrypt(key, state.encrypt(key, "probe")) == "probe"
    except Exception:  # noqa: BLE001
        return False


def main() -> int:
    env = os.environ
    cid, csec, key = env.get("X_CLIENT_ID", ""), env.get("X_CLIENT_SECRET", ""), env.get("X_STATE_KEY", "")
    secret_token = env.get("X_REFRESH_TOKEN", "")
    for v in (csec, secret_token):
        if v:
            mask(v)
    rows = []

    def record(check, ok, evidence):
        rows.append({"check": check, "status": "pass" if ok else "fail", "evidence": evidence})

    latest = None
    token = source = None
    if not key_works(key):
        # Refreshing kills the old token; with no usable key the new one could not be saved.
        record("state key", False, "X_STATE_KEY missing or unusable")
    else:
        try:
            token, source = pick_token(key, secret_token)
            mask(token)
            record("pick token", True, f"using {source}")
        except Exception as e:  # noqa: BLE001
            record("pick token", False, type(e).__name__ + ": " + str(e))

    access = None
    if token:
        for n in (1, 2):
            try:
                try:
                    tokens = xapi.refresh(cid, csec, token)
                except Exception as e:  # noqa: BLE001
                    # Stale cache (e.g. owner re-authorized): retry once with the secret.
                    if n == 1 and source == "cache" and secret_token and secret_token != token:
                        record("refresh 1 (cache)", False, type(e).__name__ + "; retrying with secret")
                        source = "secret"
                        token = secret_token
                        tokens = xapi.refresh(cid, csec, token)
                    else:
                        raise
                mask(tokens["access_token"])
                mask(tokens["refresh_token"])
                token = latest = tokens["refresh_token"]
                access = tokens["access_token"]
                record(f"refresh {n}", True, f"new access and refresh token received (source: {source})")
            except urllib.error.HTTPError as e:
                record(f"refresh {n}", False, f"HTTP {e.code}")
                break
            except Exception as e:  # noqa: BLE001
                record(f"refresh {n}", False, type(e).__name__)
                break

    if latest:
        # Save immediately: the old token is dead, so never lose the newest one.
        os.makedirs("state", exist_ok=True)
        with open(STATE_FILE, "wb") as f:
            f.write(state.encrypt(key, latest))

    if access:
        try:
            user = xapi.me(access)
            record("users/me", True, f"user id {user['id']}")
            data = xapi.bookmarks(access, user["id"], 5)
            shapes = xapi.shape(data)
            record("bookmarks", len(shapes) > 0, f"{len(shapes)} read; shapes: {json.dumps(shapes)}")
        except urllib.error.HTTPError as e:
            hint = " (no credits)" if e.code == 402 else ""
            record("bookmarks", False, f"HTTP {e.code}{hint}")
        except Exception as e:  # noqa: BLE001
            record("bookmarks", False, type(e).__name__)

    record("token saved", latest is not None and os.path.exists(STATE_FILE), STATE_FILE)

    os.makedirs("out", exist_ok=True)
    with open(OUT_FILE, "w") as f:
        json.dump(rows, f, indent=2)
    table = ["| check | status | evidence |", "|---|---|---|"]
    table += [f"| {r['check']} | {r['status']} | {r['evidence'].replace('|', '/')} |" for r in rows]
    md = "\n".join(table) + "\n"
    summary = env.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(md)
    else:
        print(md)
    return 0 if all(r["status"] == "pass" for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
