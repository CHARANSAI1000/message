"""Connected apps (user), ring confirmations (user), tool switches and clients (admin)."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.exceptions import Conflict, NotFound
from app.modules.admin import audit
from app.modules.devices import service as devices_service
from app.modules.devices.models import Device
from app.modules.mcp import tools
from app.modules.mcp.models import McpClient, McpGrant, McpRingRequest, McpToolSetting
from app.modules.mcp.oauth import SCOPES
from app.modules.accounts.services.session_service import CurrentUser


def _now() -> datetime:
    return datetime.now(timezone.utc)


def scope_info(scopes: list[str]) -> list[dict]:
    return [{"scope": s, "label": SCOPES[s][0], "sensitive": SCOPES[s][1]} for s in scopes if s in SCOPES]


# ---------------------------------------------------------------- user: connected apps
def connections(db: Session, user: CurrentUser) -> list[dict]:
    rows = db.execute(select(McpGrant, McpClient.name).join(McpClient, McpClient.id == McpGrant.client_id)
                      .where(McpGrant.user_id == user.id).order_by(McpGrant.created_at.desc())).all()
    return [{"id": str(g.id), "client_name": name, "scopes": scope_info(g.scopes), "created_at": g.created_at,
             "last_used_at": g.last_used_at} for g, name in rows]


def revoke_connection(db: Session, user: CurrentUser, grant_id: uuid.UUID, ip: str) -> None:
    row = db.execute(select(McpGrant, McpClient.name).join(McpClient, McpClient.id == McpGrant.client_id)
                     .where(McpGrant.id == grant_id, McpGrant.user_id == user.id)).first()
    if row is None:
        raise NotFound("Connection not found")
    grant, name = row
    db.delete(grant)  # cascades to its tokens and pending ring requests
    audit.record(db, actor_id=user.id, actor_label=user.username, action="mcp.revoked", target_type="mcp_client",
                 target_id=grant.client_id, details={"client": name}, ip=ip)
    db.commit()


# ---------------------------------------------------------------- user: ring confirmations
def pending_rings(db: Session, user: CurrentUser) -> list[dict]:
    rows = db.execute(select(McpRingRequest, Device.name).join(Device, Device.id == McpRingRequest.device_id)
                      .where(McpRingRequest.user_id == user.id, McpRingRequest.status == "pending",
                             McpRingRequest.expires_at > _now())
                      .order_by(McpRingRequest.created_at.desc())).all()
    return [{"id": str(r.id), "device_id": str(r.device_id), "device_name": name, "client_name": r.client_name,
             "seconds": r.seconds, "created_at": r.created_at, "expires_at": r.expires_at} for r, name in rows]


def _pending_ring(db: Session, user: CurrentUser, request_id: uuid.UUID) -> McpRingRequest:
    req = db.scalar(select(McpRingRequest).where(McpRingRequest.id == request_id, McpRingRequest.user_id == user.id)
                    .with_for_update())
    if req is None:
        raise NotFound("Request not found")
    if req.status != "pending" or req.expires_at <= _now():
        raise Conflict("This request was already handled or has expired.", code="ring_request_closed")
    return req


def decide_ring(db: Session, user: CurrentUser, request_id: uuid.UUID, approve: bool, requested_from: str,
                ip: str) -> None:
    req = _pending_ring(db, user, request_id)
    req.status, req.decided_at = ("approved" if approve else "denied"), _now()
    audit.record(db, actor_id=user.id, actor_label=user.username,
                 action="mcp.ring_approved" if approve else "mcp.ring_denied", target_type="device",
                 target_id=str(req.device_id), details={"client": req.client_name}, ip=ip)
    if not approve:
        db.commit()
        return
    # Still allowed? The admin may have switched the tool off, or the app lost the permission since.
    grant = db.get(McpGrant, req.grant_id)
    if grant is None or "devices:ring" not in grant.scopes or not tools.switches(db)["device_ring"]:
        db.rollback()
        raise Conflict("Ringing from connected apps is no longer allowed.", code="ring_not_allowed")
    # devices_service.issue commits this transaction (status + audit) together with the ring command.
    devices_service.issue(db, user, req.device_id, "ring", {"seconds": req.seconds}, requested_from)


# ---------------------------------------------------------------- admin
def tool_list(db: Session) -> list[dict]:
    on = tools.switches(db)
    return [{"name": t.name, "title": t.title, "description": t.description, "scope": t.scope,
             "sensitive": SCOPES[t.scope][1], "default": t.default, "enabled": on[t.name]}
            for t in tools.TOOLS.values()]


def set_tool(db: Session, admin: CurrentUser, name: str, enabled: bool, ip: str) -> list[dict]:
    if name not in tools.TOOLS:
        raise NotFound("Unknown tool")
    db.execute(insert(McpToolSetting).values(tool=name, enabled=enabled, updated_by=admin.id)
               .on_conflict_do_update(index_elements=["tool"],
                                      set_={"enabled": enabled, "updated_by": admin.id, "updated_at": func.now()}))
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="mcp.tool_on" if enabled else "mcp.tool_off",
                 target_type="mcp_tool", target_id=name, ip=ip)
    db.commit()
    return tool_list(db)


def client_list(db: Session) -> list[dict]:
    users = func.count(McpGrant.id)
    rows = db.execute(
        select(McpClient, users).join(McpGrant, McpGrant.client_id == McpClient.id)
        .group_by(McpClient.id).order_by(McpClient.last_used_at.desc().nulls_last()).limit(200)
    ).all()
    return [{"client_id": c.id, "name": c.name, "users": n, "created_at": c.created_at,
             "last_used_at": c.last_used_at, "redirect_hosts": sorted({_host(u) for u in c.redirect_uris})}
            for c, n in rows]


def _host(uri: str) -> str:
    from urllib.parse import urlsplit

    return urlsplit(uri).netloc


def revoke_client(db: Session, admin: CurrentUser, client_id: str, ip: str) -> int:
    client = db.get(McpClient, client_id)
    if client is None:
        raise NotFound("Unknown client")
    gone = db.scalars(delete(McpGrant).where(McpGrant.client_id == client_id).returning(McpGrant.id)).all()
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="mcp.client_revoked",
                 target_type="mcp_client", target_id=client_id, details={"client": client.name, "grants": len(gone)},
                 ip=ip)
    db.commit()
    return len(gone)
