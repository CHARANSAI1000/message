"""Our OAuth 2.1 authorization server for MCP clients (public clients, PKCE S256 only).

- Dynamic client registration (RFC 7591): https or loopback redirect URIs only, name sanitised.
- Authorization codes: single-use, 60 s, bound to client + exact redirect URI + PKCE challenge + user + scopes.
  A replayed code revokes whatever its first use issued.
- Access tokens: opaque, 1 h. Refresh tokens: 30 days, rotated on every use; presenting a rotated
  refresh token again revokes the whole grant (it was stolen or leaked).
- Only SHA-256 digests of codes and tokens are stored.
"""

import base64
import hashlib
import hmac
import ipaddress
import re
import secrets
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

from sqlalchemy import and_, delete, exists, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.modules.accounts.models.user import User
from app.modules.admin import audit
from app.modules.mcp.models import McpAuthCode, McpClient, McpGrant, McpToken

ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=30)
CODE_TTL = timedelta(seconds=60)
TOUCH_INTERVAL = timedelta(seconds=60)

MAX_REDIRECT_URIS = 5
MAX_REDIRECT_URI_LENGTH = 512
MAX_STATE_LENGTH = 500

# scope -> (plain-language label, sensitive?). Sensitive scopes are unchecked by default on the consent screen.
SCOPES: dict[str, tuple[str, bool]] = {
    "weather:read": ("See weather, solar estimates, cyclone alerts and hazards (for places it asks about or your saved default place)", False),
    "devices:read": ("See the list of your devices: names, type, online or not, battery and when last seen (no locations)", False),
    "devices:location": ("See the last known location of one of your devices", True),
    "devices:ring": ("Ask to ring one of your devices (you approve every ring in ForYou first)", True),
}
DEFAULT_SCOPES = ["weather:read", "devices:read"]

CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
VERIFIER_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


class OAuthError(Exception):
    """RFC 6749 error. `status` 400 unless stated."""

    def __init__(self, error: str, description: str, status: int = 400) -> None:
        super().__init__(description)
        self.error, self.description, self.status = error, description, status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def digest(secret: str) -> bytes:
    return hashlib.sha256(secret.encode()).digest()


def resource_url() -> str:
    return f"{issuer()}/mcp"


def issuer() -> str:
    return settings.public_origin.rstrip("/")


# ---------------------------------------------------------------- registration
def _clean_name(value: object) -> str:
    text = value if isinstance(value, str) else ""
    # Drop control/format characters (incl. bidi overrides used to disguise names) and collapse spaces.
    text = "".join(" " if ch.isspace() else ch for ch in text[:1000])
    text = "".join(ch for ch in text if unicodedata.category(ch)[0] != "C")
    text = re.sub(r"\s+", " ", text).strip()[:100].strip()
    return text or "Unnamed app"


def valid_redirect_uri(uri: object) -> bool:
    if not isinstance(uri, str) or not uri or len(uri) > MAX_REDIRECT_URI_LENGTH or uri != uri.strip():
        return False
    try:
        parts = urlsplit(uri)
        port = parts.port  # raises on a malformed port
    except ValueError:
        return False
    del port
    if parts.fragment or "#" in uri or parts.username or parts.password or not parts.hostname:
        return False
    if any(ord(ch) < 33 or ord(ch) > 126 for ch in uri):
        return False
    if parts.scheme == "https":
        return True
    if parts.scheme == "http":
        host = parts.hostname
        if host in LOOPBACK_HOSTS:
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False
    return False


def register_client(db: Session, body: object) -> dict:
    if not isinstance(body, dict):
        raise OAuthError("invalid_client_metadata", "Body must be a JSON object.")
    uris = body.get("redirect_uris")
    if not isinstance(uris, list) or not uris:
        raise OAuthError("invalid_redirect_uri", "redirect_uris is required.")
    if len(uris) > MAX_REDIRECT_URIS:
        raise OAuthError("invalid_redirect_uri", f"At most {MAX_REDIRECT_URIS} redirect URIs.")
    for uri in uris:
        if not valid_redirect_uri(uri):
            raise OAuthError("invalid_redirect_uri",
                             "Redirect URIs must be https://, or http:// on localhost/127.0.0.1 (no fragment).")
    method = body.get("token_endpoint_auth_method", "none")
    if method != "none":
        raise OAuthError("invalid_client_metadata", "Only public clients (token_endpoint_auth_method 'none') are supported.")
    grant_types = body.get("grant_types", ["authorization_code", "refresh_token"])
    if not isinstance(grant_types, list) or not set(grant_types) <= {"authorization_code", "refresh_token"} \
            or "authorization_code" not in grant_types:
        raise OAuthError("invalid_client_metadata", "grant_types must be authorization_code (+ refresh_token).")
    response_types = body.get("response_types", ["code"])
    if response_types != ["code"]:
        raise OAuthError("invalid_client_metadata", "response_types must be ['code'].")

    _cleanup(db)
    client = McpClient(id="mcp_" + secrets.token_urlsafe(24), name=_clean_name(body.get("client_name")),
                       redirect_uris=list(dict.fromkeys(uris)))
    db.add(client)
    db.commit()
    return {
        "client_id": client.id, "client_id_issued_at": int(_now().timestamp()), "client_name": client.name,
        "redirect_uris": client.redirect_uris, "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "token_endpoint_auth_method": "none",
    }


def _cleanup(db: Session) -> None:
    """Opportunistic housekeeping: expired codes/tokens and registrations nobody ever used."""
    now = _now()
    db.execute(delete(McpAuthCode).where(McpAuthCode.expires_at < now - timedelta(minutes=10)))
    db.execute(delete(McpToken).where(McpToken.expires_at < now))
    stale = select(McpClient.id).where(
        McpClient.created_at < now - timedelta(days=1), McpClient.last_used_at.is_(None),
        ~exists().where(McpGrant.client_id == McpClient.id)).limit(500)
    db.execute(delete(McpClient).where(McpClient.id.in_(stale)))


# ---------------------------------------------------------------- authorization (consent screen)
@dataclass
class AuthRequest:
    client: McpClient
    redirect_uri: str
    state: str
    code_challenge: str
    scopes: list[str]  # requested scopes we know about, in our order


def scope_list(raw: str | None) -> list[str]:
    requested = set((raw or "").split())
    known = [s for s in SCOPES if s in requested]
    return known if raw and raw.strip() else list(DEFAULT_SCOPES)


def validate_authorization(db: Session, *, client_id: str, redirect_uri: str, response_type: str, scope: str | None,
                           state: str, code_challenge: str, code_challenge_method: str,
                           resource: str | None) -> AuthRequest:
    """Errors here are shown on the consent page; we never redirect to an unverified URI."""
    client = db.get(McpClient, client_id) if client_id and len(client_id) <= 100 else None
    if client is None:
        raise OAuthError("invalid_client", "This app isn't registered with ForYou.")
    if redirect_uri not in client.redirect_uris:
        raise OAuthError("invalid_request", "The app's return address doesn't match its registration.")
    if response_type != "code":
        raise OAuthError("unsupported_response_type", "Only response_type=code is supported.")
    if code_challenge_method != "S256" or not CHALLENGE_RE.match(code_challenge or ""):
        raise OAuthError("invalid_request", "The app must use PKCE (S256).")
    if len(state or "") > MAX_STATE_LENGTH:
        raise OAuthError("invalid_request", "state is too long.")
    if resource and resource.rstrip("/") != resource_url():
        raise OAuthError("invalid_target", "This app asked for access to a different service.")
    scopes = scope_list(scope)
    if not scopes:
        raise OAuthError("invalid_scope", "The app didn't ask for anything ForYou offers.")
    return AuthRequest(client=client, redirect_uri=redirect_uri, state=state or "", code_challenge=code_challenge,
                       scopes=scopes)


def redirect_with(uri: str, params: dict[str, str]) -> str:
    params = {k: v for k, v in params.items() if v != ""}
    return uri + ("&" if urlsplit(uri).query else "?") + urlencode(params)


def approve(db: Session, req: AuthRequest, user_id: uuid.UUID, username: str, chosen: list[str], ip: str) -> str:
    scopes = [s for s in req.scopes if s in set(chosen)]
    if not scopes or len(set(chosen)) != len(scopes):
        raise OAuthError("invalid_scope", "Choose at least one of the permissions the app asked for.")
    code = secrets.token_urlsafe(32)
    db.add(McpAuthCode(code_hash=digest(code), client_id=req.client.id, user_id=user_id,
                       redirect_uri=req.redirect_uri, code_challenge=req.code_challenge, scopes=scopes,
                       expires_at=_now() + CODE_TTL))
    audit.record(db, actor_id=user_id, actor_label=username, action="mcp.approved", target_type="mcp_client",
                 target_id=req.client.id, details={"client": req.client.name, "scopes": scopes}, ip=ip)
    db.commit()
    return redirect_with(req.redirect_uri, {"code": code, "state": req.state, "iss": issuer()})


def deny_redirect(req: AuthRequest) -> str:
    return redirect_with(req.redirect_uri, {"error": "access_denied", "error_description": "The user declined.",
                                            "state": req.state, "iss": issuer()})


# ---------------------------------------------------------------- token endpoint
def _pkce_ok(verifier: str, challenge: str) -> bool:
    if not VERIFIER_RE.match(verifier or ""):
        return False
    computed = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return hmac.compare_digest(computed, challenge)


def _issue(db: Session, grant: McpGrant) -> dict:
    now = _now()
    access, refresh = "mcp_at_" + secrets.token_urlsafe(32), "mcp_rt_" + secrets.token_urlsafe(32)
    db.add_all([McpToken(token_hash=digest(access), grant_id=grant.id, kind="access", expires_at=now + ACCESS_TTL),
                McpToken(token_hash=digest(refresh), grant_id=grant.id, kind="refresh", expires_at=now + REFRESH_TTL)])
    # Expired tokens of this grant are no longer useful (rotated refresh tokens are kept until they expire).
    db.execute(delete(McpToken).where(McpToken.grant_id == grant.id, McpToken.expires_at < now))
    return {"access_token": access, "token_type": "Bearer", "expires_in": int(ACCESS_TTL.total_seconds()),
            "refresh_token": refresh, "scope": " ".join(grant.scopes)}


def _check_resource(resource: str | None) -> None:
    if resource and resource.rstrip("/") != resource_url():
        raise OAuthError("invalid_target", "Tokens are only issued for this server's MCP endpoint.")


def _active_user(db: Session, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None or user.suspended_at is not None:
        raise OAuthError("invalid_grant", "The account is not available.")
    return user


def exchange_code(db: Session, form: dict[str, str], ip: str) -> dict:
    code, client_id = form.get("code", ""), form.get("client_id", "")
    if not code or not client_id:
        raise OAuthError("invalid_request", "code and client_id are required.")
    _check_resource(form.get("resource"))
    row = db.scalar(select(McpAuthCode).where(McpAuthCode.code_hash == digest(code)).with_for_update())
    if row is None:
        raise OAuthError("invalid_grant", "Unknown or expired code.")
    if row.used_at is not None:
        # Replay: revoke what the first exchange issued (RFC 6749 §4.1.2).
        if row.grant_id:
            db.execute(delete(McpGrant).where(McpGrant.id == row.grant_id))
            audit.record(db, actor_id=row.user_id, actor_label="mcp", action="mcp.code_reuse",
                         target_type="mcp_client", target_id=row.client_id, ip=ip)
        db.commit()
        raise OAuthError("invalid_grant", "This code was already used.")
    row.used_at = _now()  # any presentation consumes the code, even a failed one
    db.commit()
    if row.expires_at < _now():
        raise OAuthError("invalid_grant", "The code expired.")
    if not hmac.compare_digest(row.client_id, client_id):
        raise OAuthError("invalid_grant", "The code was issued to another client.")
    if form.get("redirect_uri", "") != row.redirect_uri:
        raise OAuthError("invalid_grant", "redirect_uri doesn't match the authorization request.")
    if not _pkce_ok(form.get("code_verifier", ""), row.code_challenge):
        raise OAuthError("invalid_grant", "PKCE verification failed.")
    _active_user(db, row.user_id)

    grant_id = db.scalar(
        insert(McpGrant).values(id=uuid.uuid4(), user_id=row.user_id, client_id=row.client_id, scopes=row.scopes)
        .on_conflict_do_update(constraint="uq_mcp_grants_user_client", set_={"scopes": row.scopes})
        .returning(McpGrant.id))
    db.execute(update(McpAuthCode).where(McpAuthCode.code_hash == row.code_hash).values(grant_id=grant_id))
    grant = db.get_one(McpGrant, grant_id)
    db.refresh(grant)
    result = _issue(db, grant)
    db.execute(update(McpClient).where(McpClient.id == row.client_id).values(last_used_at=_now()))
    db.commit()
    return result


def refresh(db: Session, form: dict[str, str], ip: str) -> dict:
    token, client_id = form.get("refresh_token", ""), form.get("client_id", "")
    if not token or not client_id:
        raise OAuthError("invalid_request", "refresh_token and client_id are required.")
    _check_resource(form.get("resource"))
    row = db.scalar(select(McpToken).where(McpToken.token_hash == digest(token), McpToken.kind == "refresh")
                    .with_for_update())
    if row is None:
        raise OAuthError("invalid_grant", "Unknown refresh token.")
    grant = db.get(McpGrant, row.grant_id)
    if grant is None or not hmac.compare_digest(grant.client_id, client_id):
        raise OAuthError("invalid_grant", "Unknown refresh token.")
    if row.used_at is not None:
        # A rotated token came back: someone has a copy. End this connection entirely.
        audit.record(db, actor_id=grant.user_id, actor_label="mcp", action="mcp.refresh_reuse",
                     target_type="mcp_client", target_id=grant.client_id, ip=ip)
        db.execute(delete(McpGrant).where(McpGrant.id == grant.id))
        db.commit()
        raise OAuthError("invalid_grant", "This refresh token was already used; the connection was revoked.")
    if row.expires_at < _now():
        raise OAuthError("invalid_grant", "The refresh token expired.")
    requested = set((form.get("scope") or "").split())
    if requested and not requested <= set(grant.scopes):
        raise OAuthError("invalid_scope", "A refresh can't add permissions.")
    _active_user(db, grant.user_id)
    row.used_at = _now()
    result = _issue(db, grant)
    db.commit()
    return result


def revoke_token(db: Session, token: str) -> None:
    """RFC 7009: revoking a refresh token ends the connection; revoking an access token ends just that token."""
    row = db.scalar(select(McpToken).where(McpToken.token_hash == digest(token)))
    if row is None:
        return
    if row.kind == "refresh":
        db.execute(delete(McpGrant).where(McpGrant.id == row.grant_id))
    else:
        db.delete(row)
    db.commit()


# ---------------------------------------------------------------- bearer authentication for /mcp
@dataclass
class Principal:
    token_hash: bytes
    grant_id: uuid.UUID
    user_id: uuid.UUID
    username: str
    client_id: str
    client_name: str
    scopes: list[str]


def authenticate(db: Session, token: str) -> Principal | None:
    if not token or len(token) > 200:
        return None
    now = _now()
    token_hash = digest(token)
    row = db.execute(
        select(McpGrant, McpClient.name, User.username)
        .join(McpToken, and_(McpToken.grant_id == McpGrant.id, McpToken.token_hash == token_hash,
                             McpToken.kind == "access", McpToken.expires_at > now))
        .join(McpClient, McpClient.id == McpGrant.client_id)
        .join(User, User.id == McpGrant.user_id)
        .where(User.suspended_at.is_(None))
    ).first()
    if row is None:
        return None
    grant, client_name, username = row
    if grant.last_used_at is None or now - grant.last_used_at > TOUCH_INTERVAL:
        grant.last_used_at = now
        db.execute(update(McpClient).where(McpClient.id == grant.client_id).values(last_used_at=now))
        db.commit()
    return Principal(token_hash=token_hash, grant_id=grant.id, user_id=grant.user_id, username=username,
                     client_id=grant.client_id, client_name=client_name, scopes=list(grant.scopes))
