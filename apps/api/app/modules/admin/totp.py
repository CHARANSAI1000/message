"""Time-based one-time passwords (RFC 6238) for the admin's two-step sign-in.

Works with Google Authenticator, Microsoft Authenticator, 1Password, etc. The shared secret is stored
encrypted (AES-GCM, same server key as device locations) and is never shown again after setup.
"""

import base64
import hashlib
import hmac
import os
import struct
import time
import urllib.parse

STEP = 30
DIGITS = 6


def new_secret() -> str:
    return base64.b32encode(os.urandom(20)).decode().rstrip("=")


def _code(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 10 ** DIGITS:0{DIGITS}d}"


def verify(secret: str, code: str, *, at: float | None = None, last_counter: int | None = None) -> int | None:
    """Return the matched time step (allowing ±1 step of clock drift), or None. Rejects reuse via last_counter."""
    if not (code.isdigit() and len(code) == DIGITS):
        return None
    now = int((at if at is not None else time.time()) // STEP)
    for counter in (now - 1, now, now + 1):
        if last_counter is not None and counter <= last_counter:
            continue
        if hmac.compare_digest(_code(secret, counter), code):
            return counter
    return None


def provisioning_uri(secret: str, account: str, issuer: str = "ForYou Platform") -> str:
    label = urllib.parse.quote(f"{issuer}:{account}")
    query = urllib.parse.urlencode({"secret": secret, "issuer": issuer, "digits": DIGITS, "period": STEP})
    return f"otpauth://totp/{label}?{query}"
