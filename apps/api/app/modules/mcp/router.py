"""MCP server + OAuth endpoints.

Mounted without a prefix and without a feature gate: every endpoint checks the admin's "mcp" switch itself.

Bearer-token endpoints (outside /api, no cookies, CORS open so browser-based MCP clients work):
  GET  /.well-known/oauth-protected-resource[/mcp]   RFC 9728
  GET  /.well-known/oauth-authorization-server        RFC 8414
  POST /oauth/register                                RFC 7591 (public clients)
  POST /oauth/token                                   authorization_code (+PKCE) / refresh_token
  POST /oauth/revoke                                  RFC 7009
  POST /mcp                                           MCP JSON-RPC (GET/DELETE → 405)
The consent screen itself is the SPA page /oauth/authorize; it uses the cookie API under /api/v1/oauth/*.
"""

import json
import uuid
from typing import Annotated, Any
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.core.database import SessionLocal
from app.core.exceptions import Forbidden, InvalidInput, TooManyRequests
from app.core.rate_limit import limiter
from app.core.security import client_ip
from app.modules.admin import features
from app.modules.admin.router import Admin
from app.modules.mcp import oauth, outside_router, protocol, service
from app.modules.accounts.deps import AuthUser, DbSession

router = APIRouter(tags=["mcp"])

DISABLED = "The MCP server is turned off by the administrator."
CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Expose-Headers": "WWW-Authenticate, Mcp-Session-Id, Mcp-Protocol-Version",
}
PREFLIGHT = {
    **CORS,
    "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
    "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept, Mcp-Protocol-Version, Mcp-Session-Id, Last-Event-ID",
    "Access-Control-Max-Age": "600",
}
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _json(body: Any, status_code: int = 200, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(body, status_code=status_code, headers={**CORS, **NO_STORE, **(headers or {})})


def _off() -> JSONResponse | None:
    if features.is_enabled("mcp"):
        return None
    return _json({"error": "temporarily_unavailable", "error_description": DISABLED, "code": "feature_disabled"}, 503)


def _limit(key: str, limit: int, window: int) -> JSONResponse | None:
    try:
        limiter.hit(key, limit, window)
    except TooManyRequests as exc:
        return _json({"error": "slow_down", "error_description": "Too many requests. Try again later."}, 429,
                     exc.headers)
    return None


def _oauth_error(exc: oauth.OAuthError) -> JSONResponse:
    return _json({"error": exc.error, "error_description": exc.description}, exc.status)


def _scopes_supported() -> list[str]:
    return list(oauth.SCOPES)


def _prm_url() -> str:
    return f"{oauth.issuer()}/.well-known/oauth-protected-resource/mcp"


# ---------------------------------------------------------------- CORS preflight
@router.options("/mcp", include_in_schema=False)
@router.options("/oauth/token", include_in_schema=False)
@router.options("/oauth/register", include_in_schema=False)
@router.options("/oauth/revoke", include_in_schema=False)
@router.options("/.well-known/oauth-protected-resource", include_in_schema=False)
@router.options("/.well-known/oauth-protected-resource/mcp", include_in_schema=False)
@router.options("/.well-known/oauth-authorization-server", include_in_schema=False)
def preflight() -> Response:
    return Response(status_code=204, headers=PREFLIGHT)


# ---------------------------------------------------------------- metadata
@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource_metadata() -> JSONResponse:
    if (off := _off()) is not None:
        return off
    return _json({
        "resource": oauth.resource_url(), "authorization_servers": [oauth.issuer()],
        "scopes_supported": _scopes_supported(), "bearer_methods_supported": ["header"], "resource_name": "ForYou",
    }, headers={"Cache-Control": "public, max-age=300"})


@router.get("/.well-known/oauth-authorization-server")
def authorization_server_metadata() -> JSONResponse:
    if (off := _off()) is not None:
        return off
    origin = oauth.issuer()
    return _json({
        "issuer": origin,
        "authorization_endpoint": f"{origin}/oauth/authorize",
        "token_endpoint": f"{origin}/oauth/token",
        "registration_endpoint": f"{origin}/oauth/register",
        "revocation_endpoint": f"{origin}/oauth/revoke",
        "scopes_supported": _scopes_supported(),
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "authorization_response_iss_parameter_supported": True,
    }, headers={"Cache-Control": "public, max-age=300"})


# ---------------------------------------------------------------- registration, token, revoke
def _register(body: Any) -> dict:
    with SessionLocal() as db:
        return oauth.register_client(db, body)


@router.post("/oauth/register")
async def register(request: Request) -> JSONResponse:
    if (off := _off()) is not None:
        return off
    if (limited := _limit(f"mcp-reg:{client_ip(request)}", 10, 3600)) is not None:
        return limited
    try:
        body = json.loads(await request.body() or b"null")
    except ValueError:
        return _json({"error": "invalid_client_metadata", "error_description": "Body must be JSON."}, 400)
    try:
        return _json(await run_in_threadpool(_register, body), 201)
    except oauth.OAuthError as exc:
        return _oauth_error(exc)


async def _form(request: Request) -> dict[str, str] | None:
    if not request.headers.get("content-type", "").lower().startswith("application/x-www-form-urlencoded"):
        return None
    try:
        pairs = parse_qsl((await request.body()).decode(), keep_blank_values=True, strict_parsing=False,
                          max_num_fields=20)
    except (UnicodeDecodeError, ValueError):
        return None
    form: dict[str, str] = {}
    for key, value in pairs:
        if key in form:
            return None  # RFC 6749 §3.2: parameters must not be repeated
        form[key] = value[:2048]
    return form


def _token(form: dict[str, str], ip: str) -> dict:
    with SessionLocal() as db:
        grant_type = form.get("grant_type")
        if grant_type == "authorization_code":
            return oauth.exchange_code(db, form, ip)
        if grant_type == "refresh_token":
            return oauth.refresh(db, form, ip)
        raise oauth.OAuthError("unsupported_grant_type", "Use authorization_code or refresh_token.")


@router.post("/oauth/token")
async def token(request: Request) -> JSONResponse:
    if (off := _off()) is not None:
        return off
    ip = client_ip(request)
    if (limited := _limit(f"mcp-token:{ip}", 60, 60)) is not None:
        return limited
    form = await _form(request)
    if form is None:
        return _json({"error": "invalid_request", "error_description": "Send a form-encoded body."}, 400)
    try:
        return _json(await run_in_threadpool(_token, form, ip))
    except oauth.OAuthError as exc:
        return _oauth_error(exc)


def _revoke(token_value: str) -> None:
    with SessionLocal() as db:
        oauth.revoke_token(db, token_value)


@router.post("/oauth/revoke")
async def revoke(request: Request) -> Response:
    if (off := _off()) is not None:
        return off
    if (limited := _limit(f"mcp-token:{client_ip(request)}", 60, 60)) is not None:
        return limited
    form = await _form(request)
    if form is None or not form.get("token"):
        return _json({"error": "invalid_request", "error_description": "token is required."}, 400)
    await run_in_threadpool(_revoke, form["token"][:200])
    return Response(status_code=200, headers={**CORS, **NO_STORE})


# ---------------------------------------------------------------- MCP endpoint
def _unauthorized(description: str, *, invalid: bool) -> JSONResponse:
    challenge = f'Bearer resource_metadata="{_prm_url()}", scope="{" ".join(oauth.DEFAULT_SCOPES)}"'
    if invalid:
        challenge += f', error="invalid_token", error_description="{description}"'
    return _json({"error": "invalid_token" if invalid else "unauthorized", "error_description": description}, 401,
                 {"WWW-Authenticate": challenge})


def _authenticate(token_value: str) -> oauth.Principal | None:
    with SessionLocal() as db:
        return oauth.authenticate(db, token_value)


@router.get("/mcp", include_in_schema=False)
@router.delete("/mcp", include_in_schema=False)
def mcp_other() -> JSONResponse:
    # No server-to-client stream and no sessions: Streamable HTTP lets the server answer 405 here.
    return _json({"error": "method_not_allowed", "error_description": "Use POST."}, 405, {"Allow": "POST"})


@router.post("/mcp")
async def mcp(request: Request) -> Response:
    if (off := await run_in_threadpool(_off)) is not None:
        return off
    ip = client_ip(request)
    if (limited := _limit(f"mcp-ip:{ip}", 600, 60)) is not None:
        return limited
    auth = request.headers.get("authorization", "")
    scheme, _, token_value = auth.partition(" ")
    if scheme.lower() != "bearer" or not token_value.strip():
        return _unauthorized("Sign in to ForYou to use this server.", invalid=False)
    principal = await run_in_threadpool(_authenticate, token_value.strip())
    if principal is None:
        if (limited := _limit(f"mcp-badtoken:{ip}", 60, 60)) is not None:
            return limited
        return _unauthorized("The access token is invalid or expired.", invalid=True)
    if not protocol.version_header_ok(request.headers.get("mcp-protocol-version")):
        return _json(protocol.error(None, protocol.INVALID_REQUEST, "Unsupported MCP-Protocol-Version."), 400)

    try:
        payload = json.loads(await request.body())
    except ValueError:
        return _json(protocol.error(None, protocol.PARSE_ERROR, "Parse error."), 400)
    if isinstance(payload, list):
        if not payload or len(payload) > protocol.MAX_BATCH:
            return _json(protocol.error(None, protocol.INVALID_REQUEST, "Invalid batch."), 400)
        replies = [r for r in [await protocol.handle(m, principal, ip) for m in payload] if r is not None]
        return _json(replies) if replies else Response(status_code=202, headers=CORS)
    reply = await protocol.handle(payload, principal, ip)
    if reply is None:
        return Response(status_code=202, headers=CORS)
    return _json(reply)


# ---------------------------------------------------------------- consent API (cookie session, SPA page)
def _require_mcp() -> None:
    if not features.is_enabled("mcp"):
        raise features.FeatureDisabled(DISABLED, code="feature_disabled", extra={"feature": "mcp"})


McpOn = Depends(_require_mcp)


class AuthorizeParams(BaseModel):
    client_id: str = Field(max_length=100)
    redirect_uri: str = Field(max_length=oauth.MAX_REDIRECT_URI_LENGTH)
    response_type: str = Field(default="code", max_length=20)
    scope: str | None = Field(default=None, max_length=500)
    state: str = Field(default="", max_length=oauth.MAX_STATE_LENGTH)
    code_challenge: str = Field(default="", max_length=128)
    code_challenge_method: str = Field(default="", max_length=10)
    resource: str | None = Field(default=None, max_length=600)


class ApproveIn(AuthorizeParams):
    approved_scopes: list[str] = Field(max_length=10)


def _validate(db, p: AuthorizeParams) -> oauth.AuthRequest:
    try:
        return oauth.validate_authorization(
            db, client_id=p.client_id, redirect_uri=p.redirect_uri, response_type=p.response_type, scope=p.scope,
            state=p.state, code_challenge=p.code_challenge, code_challenge_method=p.code_challenge_method,
            resource=p.resource)
    except oauth.OAuthError as exc:
        raise InvalidInput(exc.description, code=exc.error) from None


@router.get("/api/v1/oauth/authorize-info", dependencies=[McpOn])
def authorize_info(params: Annotated[AuthorizeParams, Query()], user: AuthUser, db: DbSession) -> dict:
    limiter.hit(f"mcp-consent:{user.id}", limit=60, window_seconds=600)
    req = _validate(db, params)
    from sqlalchemy import select

    from app.modules.mcp.models import McpGrant

    existing = db.scalar(select(McpGrant.scopes).where(McpGrant.user_id == user.id,
                                                       McpGrant.client_id == req.client.id))
    return {
        "client_name": req.client.name, "client_id": req.client.id,
        "redirect_host": oauth.urlsplit(req.redirect_uri).netloc, "username": user.username,
        "scopes": [{"scope": s, "label": oauth.SCOPES[s][0], "sensitive": oauth.SCOPES[s][1],
                    "checked": not oauth.SCOPES[s][1]} for s in req.scopes],
        "already_connected": existing is not None,
    }


@router.post("/api/v1/oauth/approve", dependencies=[McpOn])
def approve(body: ApproveIn, request: Request, user: AuthUser, db: DbSession) -> dict:
    limiter.hit(f"mcp-consent:{user.id}", limit=60, window_seconds=600)
    req = _validate(db, body)
    try:
        return {"redirect_to": oauth.approve(db, req, user.id, user.username, body.approved_scopes, client_ip(request))}
    except oauth.OAuthError as exc:
        raise InvalidInput(exc.description, code=exc.error) from None


@router.post("/api/v1/oauth/deny", dependencies=[McpOn])
def deny(body: AuthorizeParams, user: AuthUser, db: DbSession) -> dict:
    limiter.hit(f"mcp-consent:{user.id}", limit=60, window_seconds=600)
    return {"redirect_to": oauth.deny_redirect(_validate(db, body))}


# ---------------------------------------------------------------- user: connected apps + ring approvals
@router.get("/api/v1/oauth/connections")
def connections(user: AuthUser, db: DbSession) -> dict:
    # Always available (even with the server off) so people can see and revoke what they connected.
    return {"enabled": features.is_enabled("mcp"), "connections": service.connections(db, user),
            "ring_requests": service.pending_rings(db, user)}


@router.delete("/api/v1/oauth/connections/{grant_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_connection(grant_id: uuid.UUID, request: Request, user: AuthUser, db: DbSession) -> None:
    limiter.hit(f"mcp-user-write:{user.id}", limit=60, window_seconds=600)
    service.revoke_connection(db, user, grant_id, client_ip(request))


def _requested_from(db, request_id: uuid.UUID) -> str:
    from app.modules.mcp.models import McpRingRequest

    req = db.get(McpRingRequest, request_id)
    return f"{req.client_name} (AI assistant)" if req else "a connected app"


@router.post("/api/v1/oauth/ring-requests/{request_id}/approve", status_code=status.HTTP_204_NO_CONTENT)
def approve_ring(request_id: uuid.UUID, request: Request, user: AuthUser, db: DbSession) -> None:
    limiter.hit(f"dev-ring:{user.id}", limit=10, window_seconds=600)  # same budget as ringing from the app
    if not (features.is_enabled("mcp") and features.is_enabled("devices")):
        raise Forbidden("Ringing from connected apps is turned off.", code="feature_disabled")
    service.decide_ring(db, user, request_id, True, _requested_from(db, request_id), client_ip(request))


@router.post("/api/v1/oauth/ring-requests/{request_id}/deny", status_code=status.HTTP_204_NO_CONTENT)
def deny_ring(request_id: uuid.UUID, request: Request, user: AuthUser, db: DbSession) -> None:
    limiter.hit(f"mcp-user-write:{user.id}", limit=60, window_seconds=600)
    service.decide_ring(db, user, request_id, False, "", client_ip(request))


# ---------------------------------------------------------------- admin
class ToolSwitchIn(BaseModel):
    enabled: bool


@router.get("/api/v1/admin/mcp")
def admin_overview(admin: Admin, db: DbSession) -> dict:
    limiter.hit(f"admin-read:{admin.id}", limit=300, window_seconds=60)
    return {"enabled": features.is_enabled("mcp"), "resource": oauth.resource_url(),
            "tools": service.tool_list(db), "clients": service.client_list(db)}


@router.put("/api/v1/admin/mcp/tools/{name}")
def admin_set_tool(name: str, body: ToolSwitchIn, request: Request, admin: Admin, db: DbSession) -> list[dict]:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)
    return service.set_tool(db, admin, name[:64], body.enabled, client_ip(request))


@router.post("/api/v1/admin/mcp/clients/{client_id}/revoke")
def admin_revoke_client(client_id: str, request: Request, admin: Admin, db: DbSession) -> dict:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)
    return {"grants_revoked": service.revoke_client(db, admin, client_id[:100], client_ip(request))}



# Outside MCP servers (admin): list, add, edit, remove, test, enable, allow tools.
router.include_router(outside_router.router)
