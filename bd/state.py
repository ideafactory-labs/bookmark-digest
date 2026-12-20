"""Encrypt/decrypt the rotating refresh token so it can live in the Actions cache."""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


class WrongKeyError(Exception):
    pass


def _fernet(key: str) -> Fernet:
    if not key:
        raise WrongKeyError("X_STATE_KEY is empty")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))


def encrypt(key: str, plaintext: str) -> bytes:
    return _fernet(key).encrypt(plaintext.encode())


def decrypt(key: str, blob: bytes) -> str:
    try:
        return _fernet(key).decrypt(blob).decode()
    except InvalidToken:
        raise WrongKeyError("cannot decrypt state: X_STATE_KEY is wrong or the file is corrupt") from None
