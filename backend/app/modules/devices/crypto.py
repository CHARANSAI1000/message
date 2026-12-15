"""Encryption at rest for device locations (AES-256-GCM).

A database dump or backup alone reveals no positions: every row holds a random 96-bit nonce and
the ciphertext of the coordinates. The device id is authenticated as associated data, so a row
can't be moved to another device without failing decryption. The key lives only in the server's
environment (LOCATION_ENCRYPTION_KEY), never in the database.
"""

import base64
import hashlib
import json
import logging
import os
import uuid

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings

log = logging.getLogger(__name__)
VERSION = b"\x01"
_aead: AESGCM | None = None


def _key() -> bytes:
    raw = settings.location_encryption_key.strip()
    if raw:
        key = base64.b64decode(raw)
        if len(key) != 32:
            raise ValueError("LOCATION_ENCRYPTION_KEY must be base64 of exactly 32 bytes")
        return key
    # Development/test only (production refuses to start without a key; see config.py).
    log.warning("LOCATION_ENCRYPTION_KEY not set: using the insecure development key")
    return hashlib.sha256(b"foryou-dev-location-key").digest()


def _cipher() -> AESGCM:
    global _aead
    if _aead is None:
        _aead = AESGCM(_key())
    return _aead


def encrypt(device_id: uuid.UUID, point: dict) -> tuple[bytes, bytes]:
    nonce = os.urandom(12)
    plaintext = json.dumps(point, separators=(",", ":")).encode()
    return nonce, VERSION + _cipher().encrypt(nonce, plaintext, device_id.bytes)


def decrypt(device_id: uuid.UUID, nonce: bytes, ciphertext: bytes) -> dict | None:
    if not ciphertext.startswith(VERSION):
        return None
    try:
        return json.loads(_cipher().decrypt(nonce, ciphertext[1:], device_id.bytes))
    except Exception:  # wrong key / tampered row: hide it rather than fail the whole page
        log.warning("Device location failed to decrypt (wrong key or tampered row)")
        return None


def new_key() -> str:
    return base64.b64encode(os.urandom(32)).decode()
