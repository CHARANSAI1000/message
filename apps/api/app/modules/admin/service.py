"""Admin console logic. Everything an admin changes is written to the audit log in the same transaction."""

import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import Forbidden, InvalidInput, NotFound
from app.core.realtime import hub
from app.core.security import hash_password
from app.modules.accounts.models.auth_session import AuthSession
from app.modules.messenger.models.message import Message
from app.modules.accounts.models.user import User
from app.modules.admin import audit, features, totp
from app.modules.admin.models import AuditEntry
from app.modules.devices import crypto
from app.modules.devices.models import Device
from app.modules.accounts.services.session_service import CurrentUser

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- start-up: exactly one admin from .env
ADMIN_BOOTSTRAP_LOCK = 727_003


def ensure_admin(db: Session) -> None:
    email = settings.admin_email.strip().lower()
    if not email:
        return
    # Every worker/instance runs this at start-up; the lock (held until commit) makes them take turns,
    # so two workers can't both try to create the admin account.
    db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": ADMIN_BOOTSTRAP_LOCK})
    user = db.scalar(select(User).where(User.email_is(email)))
    if user is None:
        if not settings.admin_password:
            log.warning("ADMIN_EMAIL has no account yet and ADMIN_PASSWORD is empty: admin not created")
            return
        user = User(username=_free_username(db, email.split("@")[0]), email=email,
                    password_hash=hash_password(settings.admin_password), email_verified_at=_now(), role="admin")
        db.add(user)
        db.flush()
        audit.record(db, actor_id=None, actor_label="system", action="admin.created", target_type="user",
                     target_id=str(user.id))
    elif user.role != "admin":
        user.role = "admin"
        user.email_verified_at = user.email_verified_at or _now()
        audit.record(db, actor_id=None, actor_label="system", action="admin.granted", target_type="user",
                     target_id=str(user.id))
    others = db.scalars(select(User).where(User.role == "admin", User.id != user.id)).all()
    for other in others:  # one platform, one admin: ADMIN_EMAIL is the source of truth
        other.role = "user"
        audit.record(db, actor_id=None, actor_label="system", action="admin.revoked", target_type="user",
                     target_id=str(other.id), details={"reason": "not ADMIN_EMAIL"})
    db.commit()


def _free_username(db: Session, base: str) -> str:
    base = re.sub(r"[^a-z0-9_.-]", "", base.lower())[:24] or "admin"
    base = base if len(base) >= 3 else f"{base}admin"
    name, n = base, 1
    while db.scalar(select(User.id).where(User.username == name)) is not None:
        n += 1
        name = f"{base}{n}"
    return name


# ---------------------------------------------------------------- two-step sign-in for the admin
def two_step_status(db: Session, admin: CurrentUser) -> dict:
    user = db.get_one(User, admin.id)
    return {"enabled": user.totp_enabled_at is not None, "verified": session_verified(admin)}


def session_verified(admin: CurrentUser) -> bool:
    return bool(admin.admin_verified_at and
                _now() - admin.admin_verified_at < timedelta(hours=settings.admin_session_hours))


def start_two_step(db: Session, admin: CurrentUser) -> dict:
    user = db.get_one(User, admin.id)
    if user.totp_enabled_at is not None:
        raise InvalidInput("Two-step sign-in is already set up.", code="totp_exists")
    secret = totp.new_secret()  # a fresh key every time setup starts (an earlier, unconfirmed key stops working)
    user.totp_nonce, user.totp_secret_enc = crypto.encrypt(user.id, {"s": secret})
    db.commit()
    uri = totp.provisioning_uri(secret, user.email or user.username)
    return {"secret": secret, "uri": uri, "qr": _qr_data_uri(uri)}


def _qr_data_uri(text: str) -> str:
    """QR code as an inline SVG image, made on our server (the key never goes to an outside service)."""
    import base64
    import io

    import segno

    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="svg", scale=6, border=2, dark="#000000", light="#ffffff")
    return "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode()


def confirm_two_step(db: Session, admin: CurrentUser, code: str, ip: str) -> None:
    user = db.get_one(User, admin.id)
    secret = _secret(user)
    counter = totp.verify(secret, code, last_counter=user.totp_last_counter) if secret else None
    if counter is None:
        raise Forbidden("That code is incorrect. Check your authenticator app and try again.", code="bad_totp")
    first = user.totp_enabled_at is None
    user.totp_last_counter = counter
    user.totp_enabled_at = user.totp_enabled_at or _now()
    db.execute(update(AuthSession).where(AuthSession.id == admin.session_id).values(admin_verified_at=_now()))
    audit.record(db, actor_id=user.id, actor_label=user.username,
                 action="admin.two_step_enabled" if first else "admin.signed_in", ip=ip)
    db.commit()


def _secret(user: User) -> str | None:
    if not user.totp_secret_enc or not user.totp_nonce:
        return None
    data = crypto.decrypt(user.id, user.totp_nonce, user.totp_secret_enc)
    return data.get("s") if data else None


# ---------------------------------------------------------------- features
def list_features() -> list[dict]:
    values = features.current()
    return [{"key": key, "label": meta["label"], "description": meta["description"], "enabled": values[key]}
            for key, meta in features.FEATURES.items()]


def set_feature(db: Session, admin: CurrentUser, key: str, enabled: bool, ip: str) -> list[dict]:
    if key not in features.FEATURES:
        raise NotFound("Unknown feature")
    features.set_enabled(db, key, enabled, admin.id)
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="feature.on" if enabled else "feature.off",
                 target_type="feature", target_id=key, ip=ip)
    db.commit()
    features.invalidate()
    hub.notify(_all_online_user_ids(), {"type": "features_changed"})
    return list_features()


def _all_online_user_ids() -> list[uuid.UUID]:
    return list(hub._conns.keys())  # local sockets; other instances pick it up within the cache window


# ---------------------------------------------------------------- users
def list_users(db: Session, query: str, page: int, size: int = 25) -> dict:
    stmt = select(User)
    q = query.strip().lower()
    if q:
        like = f"%{q.replace('%', '').replace('_', '')}%"
        # Emails are encrypted at rest: they can be found by the exact address only.
        stmt = stmt.where(or_(User.username.ilike(like), User.email_is(q)) if "@" in q else User.username.ilike(like))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    users = list(db.scalars(stmt.order_by(User.created_at.desc()).offset(page * size).limit(size)))
    ids = [u.id for u in users]
    last_active = dict(db.execute(select(AuthSession.user_id, func.max(AuthSession.last_seen_at))
                                  .where(AuthSession.user_id.in_(ids)).group_by(AuthSession.user_id)).all()) if ids else {}
    sessions = dict(db.execute(select(AuthSession.user_id, func.count())
                               .where(AuthSession.user_id.in_(ids)).group_by(AuthSession.user_id)).all()) if ids else {}
    devices = dict(db.execute(select(Device.user_id, func.count())
                              .where(Device.user_id.in_(ids)).group_by(Device.user_id)).all()) if ids else {}
    month_ago = _now() - timedelta(days=30)
    sent = dict(db.execute(select(Message.sender_id, func.count())
                           .where(Message.sender_id.in_(ids), Message.created_at > month_ago)
                           .group_by(Message.sender_id)).all()) if ids else {}
    return {
        "total": total, "page": page, "size": size,
        "users": [{
            "id": u.id, "username": u.username, "email": u.email, "role": u.role,
            "email_verified": u.email_verified, "created_at": u.created_at,
            "last_active_at": last_active.get(u.id) or u.last_seen_at, "suspended_at": u.suspended_at,
            "suspend_reason": u.suspend_reason, "sessions": sessions.get(u.id, 0), "devices": devices.get(u.id, 0),
            "messages_30d": sent.get(u.id, 0), "two_step": u.totp_enabled_at is not None,
        } for u in users],
    }


def suspend(db: Session, admin: CurrentUser, user_id: uuid.UUID, reason: str, ip: str) -> None:
    user = _target(db, admin, user_id)
    user.suspended_at, user.suspend_reason = _now(), reason
    session_ids = _end_sessions(db, user.id)
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="user.suspended", target_type="user",
                 target_id=str(user.id), details={"username": user.username, "reason": reason}, ip=ip)
    db.commit()
    for sid in session_ids:
        hub.disconnect_session(sid)


def unsuspend(db: Session, admin: CurrentUser, user_id: uuid.UUID, ip: str) -> None:
    user = _target(db, admin, user_id)
    user.suspended_at, user.suspend_reason = None, ""
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="user.unsuspended", target_type="user",
                 target_id=str(user.id), details={"username": user.username}, ip=ip)
    db.commit()


def sign_out_everywhere(db: Session, admin: CurrentUser, user_id: uuid.UUID, ip: str) -> int:
    user = _target(db, admin, user_id)
    session_ids = _end_sessions(db, user.id)
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="user.signed_out", target_type="user",
                 target_id=str(user.id), details={"username": user.username, "sessions": len(session_ids)}, ip=ip)
    db.commit()
    for sid in session_ids:
        hub.disconnect_session(sid)
    return len(session_ids)


def _target(db: Session, admin: CurrentUser, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFound("User not found")
    if user.id == admin.id or user.role == "admin":
        raise InvalidInput("Admins can't be suspended or signed out from the console.", code="admin_target")
    return user


def _end_sessions(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    from sqlalchemy import delete

    return list(db.scalars(delete(AuthSession).where(AuthSession.user_id == user_id).returning(AuthSession.id)))


# ---------------------------------------------------------------- audit log
def audit_page(db: Session, page: int, size: int = 50, action: str = "") -> dict:
    stmt = select(AuditEntry)
    if action:
        stmt = stmt.where(AuditEntry.action.like(f"{action.replace('%', '')}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(AuditEntry.id.desc()).offset(page * size).limit(size))
    return {"total": total, "page": page, "size": size, "entries": [{
        "id": r.id, "at": r.at, "actor": r.actor_label, "action": r.action, "target_type": r.target_type,
        "target_id": r.target_id, "details": r.details, "ip": r.ip} for r in rows]}
