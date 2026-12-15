"""Stolen / lost phone support cases.

Rules
- The public side never reveals whether an account exists: a case is always created and the response
  is identical; emails go only to the account's own address and to the contact email typed in the form.
- Verification needs all three: the code sent to the account email (entered by the owner), account
  details that match (ticked by the admin) and a police complaint (FIR) number (ticked by the admin).
- Verified opens a 24-hour window for the ONE device of the case: lost mode, ring, erase, and a private
  live-location link emailed to the case contact. The admin never sees coordinates.
- Link tokens are random (location) or HMAC-derived (cancel) and only their SHA-256 is stored. The cancel
  token is derived from the server key so every later email to the account can repeat the same link.
- Every admin action and every owner step is written to the audit log in the same transaction.
- Cases stop working 7 days after they were opened and are deleted after 30 days.
"""

import base64
import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core.exceptions import Conflict, InvalidInput, NotFound
from app.modules.accounts.models.user import User
from app.modules.admin import audit
from app.modules.admin.models import AuditEntry
from app.modules.devices import crypto
from app.modules.devices import service as devices_service
from app.modules.devices.models import Device, DeviceLocation
from app.modules.support import device_actions, emails
from app.modules.support.models import ACTIVE, SupportCase
from app.modules.support.schemas import CaseIn
from app.modules.accounts.services import otp_service
from app.modules.accounts.services.session_service import CurrentUser

CASE_LIFETIME = timedelta(days=7)
CASE_RETENTION = timedelta(days=30)
ACTION_WINDOW = timedelta(hours=24)
LOCATION_LINK_TTL = timedelta(hours=24)
TRAIL_POINTS = 20
REF_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
OTP_PURPOSE = "support_case"
PAGE_SIZE = 25


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _new_ref(db: Session) -> str:
    while True:
        raw = "".join(secrets.choice(REF_ALPHABET) for _ in range(8))
        ref = f"{raw[:4]}-{raw[4:]}"
        if db.scalar(select(SupportCase.id).where(SupportCase.ref == ref)) is None:
            return ref


def _cancel_token(case_id: uuid.UUID) -> str:
    """Reproducible per case (so every account email carries the same cancel link), never stored."""
    key = hmac.new(crypto._key(), b"foryou support cancel link v1", hashlib.sha256).digest()
    mac = hmac.new(key, case_id.bytes, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")


def _cancel_url(case: SupportCase) -> str:
    return emails.cancel_link(_cancel_token(case.id))


def _expire_if_old(case: SupportCase) -> None:
    if case.status in ACTIVE and case.created_at < _now() - CASE_LIFETIME:
        case.status, case.closed_at = "expired", _now()
        case.location_token_hash, case.location_expires_at = None, None


def _account(db: Session, case: SupportCase) -> User | None:
    return db.get(User, case.user_id) if case.user_id else None


def _audit(db: Session, case: SupportCase, action: str, *, actor: CurrentUser | None = None, ip: str = "",
           details: dict | None = None) -> None:
    audit.record(db, actor_id=actor.id if actor else None,
                 actor_label=actor.username if actor else "support form",
                 action=f"support.{action}", target_type="support_case", target_id=str(case.id),
                 details={"ref": case.ref, **(details or {})}, ip=ip)


# ================================================================ public (no sign-in)
def open_case(db: Session, body: CaseIn, ip: str) -> dict:
    condition = User.email_is(body.identifier) if "@" in body.identifier else User.username == body.identifier
    user = db.scalar(select(User).where(condition))
    device_id = None
    if user is not None:
        # Device names are encrypted at rest: compare after decrypting (an account has few devices).
        wanted = body.device_name.strip().lower()
        matches = [d.id for d in db.scalars(select(Device).where(Device.user_id == user.id))
                   if d.name.strip().lower() == wanted]
        device_id = matches[0] if len(matches) == 1 else None

    case = SupportCase(id=uuid.uuid4(), ref=_new_ref(db), user_id=user.id if user else None, device_id=device_id,
                       identifier=body.identifier, device_name=body.device_name, last_used=body.last_used,
                       fir_number=body.fir_number, contact_email=body.contact_email)
    case.cancel_token_hash = _hash(_cancel_token(case.id))
    db.add(case)
    db.flush()
    _audit(db, case, "case_opened", ip=ip, details={"matched_account": user is not None})
    db.commit()

    if user is not None and user.email:
        emails.case_opened_to_account(user.email, case.ref, case.contact_email, _cancel_url(case))
        otp_service.issue(db, user.email, OTP_PURPOSE)
    emails.case_received_to_contact(case.contact_email, case.ref)
    return {"case_ref": case.ref}


def _public_case(db: Session, ref: str) -> SupportCase | None:
    case = db.scalar(select(SupportCase).where(SupportCase.ref == ref).with_for_update())
    if case is None:
        return None
    _expire_if_old(case)
    return case


def resend_code(db: Session, ref: str) -> None:
    """Always "accepted": no hint whether the case exists or matched an account."""
    case = _public_case(db, ref)
    db.commit()
    if case is None or case.status not in ("open", "verifying") or case.email_code_ok:
        return
    account = _account(db, case)
    if account is not None and account.email:
        otp_service.issue(db, account.email, OTP_PURPOSE)


def verify_code(db: Session, ref: str, code: str, ip: str) -> dict:
    invalid = InvalidInput("That code is incorrect or has expired. Request a new one.", code="invalid_code")
    case = _public_case(db, ref)
    if case is None or case.status not in ("open", "verifying"):
        db.commit()
        raise invalid
    account = _account(db, case)
    if account is None or not account.email:
        db.commit()
        raise invalid
    if not case.email_code_ok:
        otp_service.verify(db, account.email, OTP_PURPOSE, code)  # raises (and counts the attempt) if wrong
        case.email_code_ok, case.email_code_at = True, _now()
        case.status = "verifying"
        _audit(db, case, "email_code_ok", ip=ip)
        db.commit()
    return {"case_ref": case.ref, "email_code_ok": True}


def cancel(db: Session, token: str, ip: str) -> dict:
    case = db.scalar(select(SupportCase).where(SupportCase.cancel_token_hash == _hash(token)).with_for_update())
    if case is None:
        raise NotFound("This cancel link isn't valid.", code="invalid_link")
    _expire_if_old(case)
    if case.status in ACTIVE:
        case.status, case.closed_at = "cancelled", _now()
        case.location_token_hash, case.location_expires_at = None, None
        _audit(db, case, "case_cancelled", ip=ip, details={"by": "account email link"})
    db.commit()
    return {"case_ref": case.ref, "status": case.status}


def owner_location(db: Session, token: str) -> dict:
    """The owner's live view. Only the case's device, only while the link and the case are valid."""
    expired = NotFound("This location link has expired or isn't valid.", code="link_expired")
    case = db.scalar(select(SupportCase).where(SupportCase.location_token_hash == _hash(token)))
    if case is None:
        raise expired
    now = _now()
    if (case.status != "verified" or case.created_at < now - CASE_LIFETIME
            or case.location_expires_at is None or case.location_expires_at <= now):
        raise expired
    try:
        device = device_actions.case_device(db, case)
    except NotFound:
        raise expired from None
    rows = list(db.scalars(
        select(DeviceLocation).where(DeviceLocation.device_id == device.id)
        .order_by(DeviceLocation.recorded_at.desc()).limit(TRAIL_POINTS)))
    points = [p for p in (devices_service._decrypt_row(r) for r in rows) if p is not None]
    return {
        "device_name": device.name,
        "battery_pct": device.battery_pct,
        "charging": device.charging,
        "last_seen_at": device.last_seen_at,
        "online": bool(device.session_id and device.last_seen_at and now - device.last_seen_at < devices_service.ONLINE_WINDOW),
        "lost_mode": device.lost_mode,
        "erased": device.wipe_requested_at is not None,
        "location": points[0].model_dump(mode="json") if points else None,
        "trail": [p.model_dump(mode="json") for p in points],
        "link_expires_at": case.location_expires_at,
    }


# ================================================================ admin
def _case_for_admin(db: Session, case_id: uuid.UUID, *, lock: bool = False) -> SupportCase:
    stmt = select(SupportCase).where(SupportCase.id == case_id)
    case = db.scalar(stmt.with_for_update() if lock else stmt)
    if case is None:
        raise NotFound("Support case not found")
    _expire_if_old(case)
    return case


def _window_open(case: SupportCase) -> bool:
    return bool(case.status == "verified" and case.verified_until and case.verified_until > _now())


def _summary(case: SupportCase, username: str | None) -> dict:
    return {
        "id": str(case.id), "ref": case.ref, "status": case.status, "created_at": case.created_at,
        "closed_at": case.closed_at, "identifier": case.identifier, "device_name": case.device_name,
        "matched_account": case.user_id is not None, "username": username,
        "checks": {"email_code": case.email_code_ok, "details": case.details_ok, "fir": case.fir_ok},
        "verified_until": case.verified_until, "window_open": _window_open(case),
    }


def list_cases(db: Session, status: str, page: int) -> dict:
    stmt = select(SupportCase, User.username).outerjoin(User, User.id == SupportCase.user_id)
    if status:
        stmt = stmt.where(SupportCase.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.execute(stmt.order_by(SupportCase.created_at.desc(), SupportCase.id)
                      .offset(page * PAGE_SIZE).limit(PAGE_SIZE)).all()
    for case, _ in rows:
        _expire_if_old(case)
    db.commit()
    return {"total": total, "page": page, "page_size": PAGE_SIZE, "items": [_summary(c, u) for c, u in rows]}


def case_detail(db: Session, admin: CurrentUser, case_id: uuid.UUID, ip: str) -> dict:
    case = _case_for_admin(db, case_id)
    account = _account(db, case)
    _audit(db, case, "case_viewed", actor=admin, ip=ip)
    db.commit()
    return _detail(db, case, account)


def _detail(db: Session, case: SupportCase, account: User | None) -> dict:
    devices = []
    if account is not None:
        now = _now()
        for d in db.scalars(select(Device).where(Device.user_id == account.id).order_by(Device.created_at)):
            devices.append({
                "id": str(d.id), "name": d.name, "platform": d.platform, "model": d.model,
                "signed_in": d.session_id is not None, "find_enabled": d.find_enabled,
                "online": bool(d.session_id and d.last_seen_at and now - d.last_seen_at < devices_service.ONLINE_WINDOW),
                "last_seen_at": d.last_seen_at, "battery_pct": d.battery_pct, "lost_mode": d.lost_mode,
                "erase_pending": d.wipe_requested_at is not None and d.wipe_completed_at is None,
                "erased": d.wipe_completed_at is not None, "added_at": d.created_at,
            })
    history = db.scalars(
        select(AuditEntry).where(AuditEntry.target_type == "support_case", AuditEntry.target_id == str(case.id),
                                 AuditEntry.action != "support.case_viewed")
        .order_by(AuditEntry.id)).all()
    return {
        **_summary(case, account.username if account else None),
        "submitted": {
            "identifier": case.identifier, "device_name": case.device_name, "last_used": case.last_used,
            "fir_number": case.fir_number, "contact_email": case.contact_email,
        },
        "account": None if account is None else {
            "username": account.username, "email_masked": emails.mask_email(account.email),
            "has_email": bool(account.email), "signed_up": account.created_at.strftime("%Y-%m"),
            "suspended": account.suspended_at is not None, "devices": devices,
        },
        "device_id": str(case.device_id) if case.device_id else None,
        "check_details": {
            "email_code": {"ok": case.email_code_ok, "at": case.email_code_at},
            "details": {"ok": case.details_ok, "at": case.details_at, "by": str(case.details_by) if case.details_by else None},
            "fir": {"ok": case.fir_ok, "at": case.fir_at, "by": str(case.fir_by) if case.fir_by else None},
        },
        "verified_at": case.verified_at,
        "location_link": {
            "active": bool(case.location_token_hash and case.location_expires_at and case.location_expires_at > _now()),
            "expires_at": case.location_expires_at,
        },
        "history": [{"at": e.at, "action": e.action, "actor": e.actor_label, "details": {
            k: v for k, v in (e.details or {}).items() if k != "ref"}} for e in history],
    }


def _respond(db: Session, case: SupportCase) -> dict:
    db.refresh(case)
    return _detail(db, case, _account(db, case))


def _require_pending(case: SupportCase) -> None:
    if case.status not in ("open", "verifying"):
        raise Conflict("This case can no longer be changed.", code="case_locked")


def set_check(db: Session, admin: CurrentUser, case_id: uuid.UUID, check: str, ok: bool, ip: str) -> dict:
    case = _case_for_admin(db, case_id, lock=True)
    _require_pending(case)
    if case.user_id is None and ok:
        raise Conflict("No account matches this case, so it can't be verified.", code="no_account")
    now = _now()
    if check == "details":
        case.details_ok, case.details_by, case.details_at = ok, admin.id if ok else None, now if ok else None
    else:
        case.fir_ok, case.fir_by, case.fir_at = ok, admin.id if ok else None, now if ok else None
    if ok and case.status == "open":
        case.status = "verifying"
    _audit(db, case, f"check_{check}_{'ok' if ok else 'cleared'}", actor=admin, ip=ip)
    db.commit()
    return _respond(db, case)


def choose_device(db: Session, admin: CurrentUser, case_id: uuid.UUID, device_id: uuid.UUID, ip: str) -> dict:
    case = _case_for_admin(db, case_id, lock=True)
    _require_pending(case)
    if case.user_id is None or db.scalar(select(Device.id).where(
            Device.id == device_id, Device.user_id == case.user_id)) is None:
        raise NotFound("That device isn't on this account.", code="no_device")
    case.device_id = device_id
    _audit(db, case, "device_chosen", actor=admin, ip=ip, details={"device_id": str(device_id)})
    db.commit()
    return _respond(db, case)


def mark_verified(db: Session, admin: CurrentUser, case_id: uuid.UUID, ip: str) -> dict:
    case = _case_for_admin(db, case_id, lock=True)
    _require_pending(case)
    if case.user_id is None:
        raise Conflict("No account matches this case.", code="no_account")
    if not (case.email_code_ok and case.details_ok and case.fir_ok):
        raise Conflict("All three checks are needed: email code, account details and FIR.", code="checks_incomplete")
    if case.device_id is None:
        raise Conflict("Choose which of the account's devices this case is about first.", code="no_device")
    device_actions.case_device(db, case)
    now = _now()
    case.status, case.verified_by, case.verified_at, case.verified_until = "verified", admin.id, now, now + ACTION_WINDOW
    _audit(db, case, "case_verified", actor=admin, ip=ip, details={"device_id": str(case.device_id)})
    db.commit()
    account = _account(db, case)
    if account is not None and account.email:
        emails.case_verified_to_account(account.email, case.ref, _cancel_url(case))
    return _respond(db, case)


def _require_window(db: Session, case_id: uuid.UUID) -> SupportCase:
    case = _case_for_admin(db, case_id, lock=True)
    if case.status != "verified":
        db.commit()
        raise Conflict("The case must be verified first.", code="not_verified")
    if not _window_open(case):
        db.commit()
        raise Conflict("The 24-hour action window for this case has ended.", code="window_closed")
    return case


def _tell_account(db: Session, case: SupportCase, what: str) -> None:
    account = _account(db, case)
    if account is not None and account.email:
        emails.action_to_account(account.email, case.ref, what, _cancel_url(case))


def lost_mode(db: Session, admin: CurrentUser, case_id: uuid.UUID, enabled: bool, message: str, contact: str,
              ip: str) -> dict:
    case = _require_window(db, case_id)
    _audit(db, case, "lost_mode_on" if enabled else "lost_mode_off", actor=admin, ip=ip,
           details={"device_id": str(case.device_id)})
    device_actions.set_lost_mode(db, case, enabled, message, contact)  # commits the audit row with the change
    _tell_account(db, case, f"Lost mode was turned {'on' if enabled else 'off'} for {case.device_name}")
    return _respond(db, case)


def ring(db: Session, admin: CurrentUser, case_id: uuid.UUID, seconds: int, ip: str) -> dict:
    case = _require_window(db, case_id)
    _audit(db, case, "ring", actor=admin, ip=ip, details={"device_id": str(case.device_id), "seconds": seconds})
    device_actions.ring(db, case, seconds)
    _tell_account(db, case, f"{case.device_name} was made to ring")
    return _respond(db, case)


def erase(db: Session, admin: CurrentUser, case_id: uuid.UUID, ip: str) -> dict:
    case = _require_window(db, case_id)
    _audit(db, case, "erase", actor=admin, ip=ip, details={"device_id": str(case.device_id)})
    device_actions.erase(db, case)
    _tell_account(db, case, f"ForYou is being erased from {case.device_name} (it was signed out and erases itself when it next connects)")
    return _respond(db, case)


def send_location_link(db: Session, admin: CurrentUser, case_id: uuid.UUID, ip: str) -> dict:
    case = _require_window(db, case_id)
    device = device_actions.case_device(db, case)
    token = secrets.token_urlsafe(32)
    case.location_token_hash, case.location_expires_at = _hash(token), _now() + LOCATION_LINK_TTL
    _audit(db, case, "location_link_sent", actor=admin, ip=ip, details={"device_id": str(device.id)})
    db.commit()
    emails.location_link_to_contact(case.contact_email, case.ref, device.name, emails.location_link(token))
    _tell_account(db, case, f"a private live-location link for {device.name} was emailed to the case contact "
                            f"{emails.mask_email(case.contact_email)} (valid 24 hours)")
    return _respond(db, case)


def close_case(db: Session, admin: CurrentUser, case_id: uuid.UUID, ip: str) -> dict:
    case = _case_for_admin(db, case_id, lock=True)
    if case.status not in ACTIVE:
        db.commit()
        raise Conflict("This case is already finished.", code="case_finished")
    case.status, case.closed_at = "closed", _now()
    case.location_token_hash, case.location_expires_at = None, None
    _audit(db, case, "case_closed", actor=admin, ip=ip)
    db.commit()
    return _respond(db, case)


# ================================================================ housekeeping
def delete_expired(db: Session) -> None:
    """Called by the periodic maintenance job (the caller commits).

    Active cases older than 7 days become "expired" (links stop working); every case is deleted 30 days
    after it was opened. The audit log keeps the record of what happened.
    """
    now = _now()
    db.execute(update(SupportCase)
               .where(SupportCase.status.in_(ACTIVE), SupportCase.created_at < now - CASE_LIFETIME)
               .values(status="expired", closed_at=now, location_token_hash=None, location_expires_at=None))
    db.execute(delete(SupportCase).where(SupportCase.created_at < now - CASE_RETENTION))

