"""Encryption at rest for personal data (AES-256-GCM) and blind indexes for lookups.

Why: a database dump, backup or breach of the database provider must not reveal who our users are.
Personal columns are stored as ciphertext; the keys live only in the server's environment.

- DATA_ENCRYPTION_KEYS: versioned keys, e.g. "1:<base64 32 bytes>,2:<base64 32 bytes>". New data is encrypted
  with the highest version; every listed version can still be decrypted, so keys can be rotated
  (`python -m app.core.rekey` re-encrypts everything with the newest key).
- DATA_INDEX_KEY: base64 32 bytes for blind indexes — keyed one-way fingerprints that let us find a row
  by an exact value (e.g. "the account with this email") without storing the value readable.

Ciphertext layout: b"E" | key version (1 byte) | nonce (12 bytes) | AES-GCM ciphertext+tag.
Each column has its own associated data ("users.email", …), so a value can't be moved to another column.
"""

import base64
import hashlib
import hmac
import logging
import os
from functools import lru_cache

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings

log = logging.getLogger(__name__)
MAGIC = b"E"


class DecryptionError(Exception):
    pass


def _dev_key(label: str) -> bytes:
    return hashlib.sha256(f"foryou-dev-{label}".encode()).digest()


@lru_cache(maxsize=1)
def _keys() -> tuple[int, dict[int, AESGCM]]:
    raw = settings.data_encryption_keys.strip()
    if not raw:
        log.warning("DATA_ENCRYPTION_KEYS not set: using the insecure development key")
        return 1, {1: AESGCM(_dev_key("data-v1"))}
    keys: dict[int, AESGCM] = {}
    for part in raw.split(","):
        version, _, b64 = part.strip().partition(":")
        key = base64.b64decode(b64)
        if not version.isdigit() or not 1 <= int(version) <= 255 or len(key) != 32:
            raise ValueError("DATA_ENCRYPTION_KEYS entries must look like <version 1-255>:<base64 of 32 bytes>")
        keys[int(version)] = AESGCM(key)
    return max(keys), keys


@lru_cache(maxsize=1)
def _index_key() -> bytes:
    raw = settings.data_index_key.strip()
    if not raw:
        log.warning("DATA_INDEX_KEY not set: using the insecure development key")
        return _dev_key("index")
    key = base64.b64decode(raw)
    if len(key) != 32:
        raise ValueError("DATA_INDEX_KEY must be base64 of exactly 32 bytes")
    return key


def encrypt(plaintext: bytes, context: str) -> bytes:
    version, keys = _keys()
    nonce = os.urandom(12)
    return MAGIC + bytes([version]) + nonce + keys[version].encrypt(nonce, plaintext, context.encode())


def decrypt(blob: bytes, context: str) -> bytes:
    if len(blob) < 2 + 12 + 16 or blob[:1] != MAGIC:
        raise DecryptionError("not an encrypted value")
    _, keys = _keys()
    key = keys.get(blob[1])
    if key is None:
        raise DecryptionError(f"key version {blob[1]} is not configured")
    try:
        return key.decrypt(blob[2:14], blob[14:], context.encode())
    except Exception as exc:  # wrong key, tampered data, or moved between columns
        raise DecryptionError("cannot decrypt (wrong key or tampered data)") from exc


def key_version(blob: bytes) -> int:
    return blob[1]


def current_key_version() -> int:
    return _keys()[0]


def blind_index(value: str | bytes, purpose: str) -> bytes:
    """Keyed one-way fingerprint for exact-match lookups. Same input → same output; not reversible."""
    data = value.encode() if isinstance(value, str) else value
    return hmac.new(_index_key(), purpose.encode() + b"\x00" + data, hashlib.sha256).digest()


def new_key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def reset_cache() -> None:
    """For tests and key rotation: re-read keys from settings."""
    _keys.cache_clear()
    _index_key.cache_clear()
