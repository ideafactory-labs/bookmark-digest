"""Which bookmarks have already been digested, kept encrypted next to the X token.

Stored as JSON in state/seen.enc, in the same Actions cache entry as state/x.enc and
encrypted with the same X_STATE_KEY: {"initialized": bool, "user_id": str|None,
"seen": [ids, newest first]}. Bookmarks become seen only after their digest is
published (`python -m bd.seen commit out/pending.json`), so a failed run retries them.
"""
import json
import os
import sys

from bd import state

SEEN_FILE = "state/seen.enc"
CAP = 2000


def empty() -> dict:
    return {"initialized": False, "user_id": None, "seen": []}


def load(key: str, path: str = SEEN_FILE) -> dict:
    """The stored record, or an empty, uninitialized one if there is none yet."""
    if not os.path.exists(path):
        return empty()
    with open(path, "rb") as f:
        data = json.loads(state.decrypt(key, f.read()))
    return {**empty(), **data}


def save(key: str, data: dict, path: str = SEEN_FILE) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(state.encrypt(key, json.dumps(data)))


def commit(data: dict, ids: list) -> dict:
    """Mark ids seen (newest first), drop duplicates, keep the newest CAP."""
    merged, have = [], set()
    for i in list(ids) + list(data.get("seen", [])):
        if i not in have:
            have.add(i)
            merged.append(i)
    return {**data, "initialized": True, "seen": merged[:CAP]}


def main(argv: list) -> int:
    if len(argv) != 2 or argv[0] != "commit":
        print("usage: python -m bd.seen commit PENDING_JSON")
        return 2
    key = os.environ.get("X_STATE_KEY", "")
    with open(argv[1]) as f:
        pending = json.load(f)
    data = commit(load(key), pending["ids"])
    if pending.get("user_id") and not data.get("user_id"):
        data["user_id"] = pending["user_id"]
    save(key, data)
    print(f"marked {len(pending['ids'])} bookmark(s) seen; {len(data['seen'])} remembered")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
