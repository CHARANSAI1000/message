"""ICE server configuration for WebRTC calls (STUN always; TURN when configured).

Our own relay (preferred, no third party): coturn with `use-auth-secret`. For each signed-in caller we
mint a credential that expires (TURN REST API scheme, understood by coturn natively):
    username   = "<unix expiry>:<opaque user ref>"
    credential = base64(HMAC-SHA1(TURN_SHARED_SECRET, username))
coturn recomputes the HMAC with the same secret, so it needs no database and no call back to us.
Leaked credentials stop working at expiry; the shared secret never leaves the servers.
"""

import base64
import hashlib
import hmac
import logging
import time
import urllib.request
import uuid

from app.core.config import settings
from app.core import runtime_config as rc

log = logging.getLogger(__name__)
STUN = [{"urls": ["stun:stun.cloudflare.com:3478", "stun:stun.l.google.com:19302"]}]


def turn_credentials(user_id: uuid.UUID, *, now: float | None = None) -> tuple[str, str, int]:
    """Short-lived (username, credential, expires_at) for our own coturn relays."""
    secret = rc.get("calls.turn_shared_secret")
    expires = int(now if now is not None else time.time()) + settings.turn_credential_ttl_seconds
    # Opaque per-user reference (not the raw id) so relay logs don't reveal who called.
    ref = hmac.new(secret.encode(), user_id.bytes, hashlib.sha256).hexdigest()[:16]
    username = f"{expires}:{ref}"
    digest = hmac.new(secret.encode(), username.encode(), hashlib.sha1).digest()
    return username, base64.b64encode(digest).decode(), expires


def own_turn_enabled() -> bool:
    return bool(rc.get("calls.turn_servers").strip() and rc.get("calls.turn_shared_secret"))


def ice_servers(user_id: uuid.UUID | None = None) -> list[dict]:
    """STUN always; our own relay (set in the admin portal) for signed-in callers."""
    servers = list(STUN)
    if own_turn_enabled() and user_id is not None:
        username, credential, _ = turn_credentials(user_id)
        servers.append({
            "urls": [u.strip() for u in rc.get("calls.turn_servers").split(",") if u.strip()],
            "username": username,
            "credential": credential,
        })
    return servers
