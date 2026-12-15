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
import json
import logging
import time
import urllib.request
import uuid

from app.core.config import settings
from app.core.outbound import https_open

log = logging.getLogger(__name__)
STUN = [{"urls": ["stun:stun.cloudflare.com:3478", "stun:stun.l.google.com:19302"]}]
CLOUDFLARE_URL = "https://rtc.live.cloudflare.com/v1/turn/keys/{key_id}/credentials/generate-ice-servers"


def turn_credentials(user_id: uuid.UUID, *, now: float | None = None) -> tuple[str, str, int]:
    """Short-lived (username, credential, expires_at) for our own coturn relays."""
    expires = int(now if now is not None else time.time()) + settings.turn_credential_ttl_seconds
    # Opaque per-user reference (not the raw id) so relay logs don't reveal who called.
    ref = hmac.new(settings.turn_shared_secret.encode(), user_id.bytes, hashlib.sha256).hexdigest()[:16]
    username = f"{expires}:{ref}"
    digest = hmac.new(settings.turn_shared_secret.encode(), username.encode(), hashlib.sha1).digest()
    return username, base64.b64encode(digest).decode(), expires


def own_turn_enabled() -> bool:
    return bool(settings.turn_servers.strip() and settings.turn_shared_secret)


def ice_servers(user_id: uuid.UUID | None = None) -> list[dict]:
    servers = list(STUN)
    if own_turn_enabled() and user_id is not None:
        username, credential, _ = turn_credentials(user_id)
        servers.append({
            "urls": [u.strip() for u in settings.turn_servers.split(",") if u.strip()],
            "username": username,
            "credential": credential,
        })
    elif settings.cloudflare_turn_key_id and settings.cloudflare_turn_api_token:
        try:
            req = urllib.request.Request(
                CLOUDFLARE_URL.format(key_id=settings.cloudflare_turn_key_id),
                data=json.dumps({"ttl": 86400}).encode(), method="POST",
                headers={"Authorization": f"Bearer {settings.cloudflare_turn_api_token}", "Content-Type": "application/json"},
            )
            with https_open(req, timeout=8) as resp:
                body = json.loads(resp.read())
            got = body.get("iceServers")
            servers += got if isinstance(got, list) else [got] if got else []
        except Exception:
            log.warning("Could not fetch Cloudflare TURN credentials; calls fall back to STUN only")
    elif settings.turn_urls:
        servers.append({
            "urls": [u.strip() for u in settings.turn_urls.split(",") if u.strip()],
            "username": settings.turn_username,
            "credential": settings.turn_credential,
        })
    return servers
