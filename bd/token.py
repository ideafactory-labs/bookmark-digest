"""Shared X token logic for the probe and the digest: pick, refresh, save."""
import os

from bd import state, xapi

STATE_FILE = "state/x.enc"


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


def save(key: str, token: str, path: str = STATE_FILE) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(state.encrypt(key, token))


def refresh_and_save(cid, csec, key, secret_token, path: str = STATE_FILE):
    """Refresh once (cache first, then fall back to the secret) and save the new
    refresh token immediately. Returns the access token. Masks every token."""
    for v in (csec, secret_token):
        if v:
            mask(v)
    if not key_works(key):
        raise RuntimeError("X_STATE_KEY missing or unusable")
    token, source = pick_token(key, secret_token, path)
    mask(token)
    try:
        tokens = xapi.refresh(cid, csec, token)
    except Exception:  # noqa: BLE001
        if source == "cache" and secret_token and secret_token != token:
            tokens = xapi.refresh(cid, csec, secret_token)
        else:
            raise
    mask(tokens["access_token"])
    mask(tokens["refresh_token"])
    save(key, tokens["refresh_token"], path)
    return tokens["access_token"]
