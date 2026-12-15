"""Super admin console protection.

Layers (every admin request):
  1. account role = admin (only ADMIN_EMAIL, from .env)          — `require_admin_account`
  2. optional network allow-list (ADMIN_ALLOWED_NETWORKS, .env)  — same
  3. console unlocked on THIS sign-in within ADMIN_SESSION_HOURS, by the account password when two-step is off,
     or by a passkey, authenticator code or one-time recovery code, and used within ADMIN_IDLE_MINUTES — `require_unlocked`
  4. sensitive actions: unlocked/confirmed within ADMIN_STEPUP_MINUTES        — `require_fresh`
Every unlock emails the admin (who/what/where) and is audited.
"""

import ipaddress
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from fastapi import Request
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session
from webauthn import (
    generate_authentication_options, generate_registration_options, options_to_json,
    verify_authentication_response, verify_registration_response,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor, ResidentKeyRequirement, UserVerificationRequirement,
)

from app.core.config import settings
from app.core.crypto import blind_index
from app.core.exceptions import Forbidden, InvalidInput, NotFound
from app.core.security import client_ip
from app.modules.accounts.models.auth_session import AuthSession
from app.modules.accounts.models.user import User
from app.modules.accounts.services.session_service import CurrentUser
from app.modules.admin import audit, totp
from app.modules.admin.models import AdminPasskey, AdminRecoveryCode

CHALLENGE_SECONDS = 300
ACTIVITY_WRITE_SECONDS = 30
RECOVERY_CODES = 10


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ gate checks
def check_network(request: Request) -> None:
    allowed = [n.strip() for n in settings.admin_allowed_networks.split(",") if n.strip()]
    if not allowed:
        return
    try:
        ip = ipaddress.ip_address(client_ip(request))
        if any(ip in ipaddress.ip_network(n, strict=False) for n in allowed):
            return
    except ValueError:
        pass
    raise Forbidden("The admin console can't be used from this network.", code="admin_network_blocked")


def _session(db: Session, admin: CurrentUser) -> AuthSession:
    return db.get_one(AuthSession, admin.session_id)


def lock_state(session: AuthSession) -> str:
    """'unlocked', 'locked' (never/expired), or 'idle' (unlocked but unused too long)."""
    now = _now()
    if not session.admin_verified_at or now - session.admin_verified_at > timedelta(hours=settings.admin_session_hours):
        return "locked"
    if not session.admin_active_at or now - session.admin_active_at > timedelta(minutes=settings.admin_idle_minutes):
        return "idle"
    return "unlocked"


def require_unlocked(db: Session, admin: CurrentUser) -> AuthSession:
    session = _session(db, admin)
    state = lock_state(session)
    if state != "unlocked":
        raise Forbidden("The admin console is locked. Unlock it to continue." if state == "idle" else
                        "Confirm it's you to open the admin console.", code="admin_two_step_required",
                        extra={"reason": state})
    if _now() - session.admin_active_at > timedelta(seconds=ACTIVITY_WRITE_SECONDS):
        session.admin_active_at = _now()  # sliding idle timer (written at most every 30 s)
        db.commit()
    return session


def require_fresh(db: Session, admin: CurrentUser) -> None:
    session = require_unlocked(db, admin)
    if not session.admin_stepup_at or _now() - session.admin_stepup_at > timedelta(minutes=settings.admin_stepup_minutes):
        raise Forbidden("Confirm it's you to make this change.", code="admin_reauth_required")


# ------------------------------------------------------------------ unlocking
def _unlocked(db: Session, admin: CurrentUser, method: str, request: Request) -> None:
    now = _now()
    db.execute(update(AuthSession).where(AuthSession.id == admin.session_id).values(
        admin_verified_at=now, admin_stepup_at=now, admin_active_at=now,
        admin_challenge=None, admin_challenge_purpose=None, admin_challenge_expires_at=None))
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="admin.unlocked",
                 details={"method": method}, ip=client_ip(request))
    db.commit()
    _alert(db, admin, f"The admin console was unlocked with {method}", request)


def unlock_with_code(db: Session, admin: CurrentUser, code: str, request: Request) -> None:
    from app.modules.admin import service

    if db.get_one(User, admin.id).totp_enabled_at is None and not can_start_setup(db, admin):
        # Finishing a NEW authenticator needs an unlocked console too (an old, unconfirmed key can't be used).
        raise Forbidden("Unlock the admin console first, then set up two-step sign-in.", code="admin_two_step_required")
    service.confirm_two_step(db, admin, code, client_ip(request))  # verifies TOTP (+ first-time setup)
    _unlocked(db, admin, "the authenticator app", request)


def unlock_with_recovery_code(db: Session, admin: CurrentUser, code: str, request: Request) -> int:
    digest = blind_index(code.strip().lower().replace("-", ""), "admin.recovery")
    row = db.scalar(select(AdminRecoveryCode).where(AdminRecoveryCode.user_id == admin.id,
                                                    AdminRecoveryCode.code_hash == digest,
                                                    AdminRecoveryCode.used_at.is_(None)))
    if row is None:
        raise Forbidden("That recovery code is wrong or already used.", code="bad_recovery_code")
    row.used_at = _now()
    db.flush()
    _unlocked(db, admin, "a recovery code", request)
    return recovery_codes_left(db, admin.id)


def can_unlock_with_password(db: Session, admin: CurrentUser) -> bool:
    """Password unlock is the console credential whenever authenticator two-step is off."""
    user = db.get_one(User, admin.id)
    return (not settings.admin_require_two_step and user.totp_enabled_at is None
            and user.password_hash is not None)


def unlock_with_password(db: Session, admin: CurrentUser, password: str, request: Request) -> None:
    from app.core.security import verify_password

    if not can_unlock_with_password(db, admin):
        raise Forbidden("Use your authenticator app or passkey to unlock.", code="password_unlock_not_allowed")
    user = db.get_one(User, admin.id)
    if not verify_password(user.password_hash, password):
        audit.record(db, actor_id=admin.id, actor_label=admin.username, action="admin.unlock_failed",
                     details={"method": "password"}, ip=client_ip(request))
        db.commit()
        raise Forbidden("Password is incorrect.", code="bad_password")
    _unlocked(db, admin, "the account password (two-step sign-in is off)", request)


def can_start_setup(db: Session, admin: CurrentUser) -> bool:
    """New authenticator: only from an unlocked console — except first-time setup when two-step is mandatory."""
    if lock_state(_session(db, admin)) == "unlocked":
        return True
    return settings.admin_require_two_step and db.get_one(User, admin.id).totp_enabled_at is None


def disable_two_step(db: Session, admin: CurrentUser, code: str, request: Request) -> None:
    if settings.admin_require_two_step:
        raise Forbidden("Two-step sign-in is required on this server and can't be turned off.", code="two_step_required")
    user = db.get_one(User, admin.id)
    if user.totp_enabled_at is None:
        raise InvalidInput("Two-step sign-in is already off.", code="two_step_off")
    from app.modules.admin import service

    secret = service._secret(user)
    counter = totp.verify(secret, code, last_counter=user.totp_last_counter) if secret else None
    if counter is None:
        raise Forbidden("That code is incorrect. Check your authenticator app and try again.", code="bad_totp")
    user.totp_secret_enc = user.totp_nonce = user.totp_enabled_at = user.totp_last_counter = None
    db.execute(delete(AdminRecoveryCode).where(AdminRecoveryCode.user_id == admin.id))  # they belong to two-step
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="admin.two_step_disabled",
                 ip=client_ip(request))
    db.commit()
    _alert(db, admin, "Two-step sign-in was turned OFF for your admin account", request)


# ------------------------------------------------------------------ passkeys (WebAuthn)
def _rp(request: Request) -> tuple[str, str]:
    """(rp_id, origin) — the page's own origin, which must be one of ours."""
    origin = (request.headers.get("origin") or settings.public_origin).rstrip("/")
    if origin not in settings.allowed_origins:
        raise Forbidden("Unknown origin", code="bad_origin")
    return urlparse(origin).hostname or "localhost", origin


def _store_challenge(db: Session, admin: CurrentUser, challenge: bytes, purpose: str) -> None:
    db.execute(update(AuthSession).where(AuthSession.id == admin.session_id).values(
        admin_challenge=challenge, admin_challenge_purpose=purpose,
        admin_challenge_expires_at=_now() + timedelta(seconds=CHALLENGE_SECONDS)))
    db.commit()


def _take_challenge(db: Session, admin: CurrentUser, purpose: str) -> bytes:
    s = _session(db, admin)
    if (s.admin_challenge is None or s.admin_challenge_purpose != purpose
            or not s.admin_challenge_expires_at or s.admin_challenge_expires_at < _now()):
        raise InvalidInput("That request expired. Try again.", code="challenge_expired")
    challenge = s.admin_challenge
    s.admin_challenge = s.admin_challenge_purpose = s.admin_challenge_expires_at = None  # single use
    db.flush()
    return challenge


def registration_options(db: Session, admin: CurrentUser, request: Request) -> dict:
    rp_id, _ = _rp(request)
    user = db.get_one(User, admin.id)
    existing = db.scalars(select(AdminPasskey.credential_id).where(AdminPasskey.user_id == admin.id)).all()
    opts = generate_registration_options(
        rp_id=rp_id, rp_name="ForYou admin", user_name=user.email or user.username, user_id=admin.id.bytes,
        user_display_name=user.username,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED, user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=c) for c in existing],
    )
    _store_challenge(db, admin, opts.challenge, "register")
    return json.loads(options_to_json(opts))


def register_passkey(db: Session, admin: CurrentUser, credential: dict, name: str, request: Request) -> dict:
    rp_id, origin = _rp(request)
    challenge = _take_challenge(db, admin, "register")
    try:
        v = verify_registration_response(credential=credential, expected_challenge=challenge, expected_rp_id=rp_id,
                                         expected_origin=origin, require_user_verification=True)
    except Exception as exc:
        db.commit()
        raise InvalidInput("The passkey couldn't be verified. Try again.", code="passkey_failed") from exc
    if len(db.scalars(select(AdminPasskey.id).where(AdminPasskey.user_id == admin.id)).all()) >= 10:
        raise InvalidInput("You already have 10 passkeys. Remove one first.", code="too_many_passkeys")
    key = AdminPasskey(user_id=admin.id, credential_id=v.credential_id, public_key=v.credential_public_key,
                       sign_count=v.sign_count, name=(name.strip() or "Passkey")[:60])
    db.add(key)
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="admin.passkey_added",
                 target_type="passkey", target_id=str(key.id), ip=client_ip(request))
    db.commit()
    _alert(db, admin, f"A new passkey “{key.name}” was added to your admin account", request)
    return {"id": key.id, "name": key.name}


def authentication_options(db: Session, admin: CurrentUser, request: Request) -> dict:
    rp_id, _ = _rp(request)
    creds = db.scalars(select(AdminPasskey.credential_id).where(AdminPasskey.user_id == admin.id)).all()
    if not creds:
        raise InvalidInput("No passkey is set up yet.", code="no_passkey")
    opts = generate_authentication_options(rp_id=rp_id, user_verification=UserVerificationRequirement.REQUIRED,
                                           allow_credentials=[PublicKeyCredentialDescriptor(id=c) for c in creds])
    _store_challenge(db, admin, opts.challenge, "auth")
    return json.loads(options_to_json(opts))


def unlock_with_passkey(db: Session, admin: CurrentUser, credential: dict, request: Request) -> None:
    rp_id, origin = _rp(request)
    challenge = _take_challenge(db, admin, "auth")
    from webauthn.helpers import base64url_to_bytes

    try:
        raw_id = base64url_to_bytes(str(credential.get("rawId") or credential.get("id") or ""))
    except Exception:
        raw_id = b""
    key = db.scalar(select(AdminPasskey).where(AdminPasskey.user_id == admin.id, AdminPasskey.credential_id == raw_id))
    if key is None:
        db.commit()
        raise Forbidden("That passkey isn't registered for this admin.", code="passkey_failed")
    try:
        v = verify_authentication_response(credential=credential, expected_challenge=challenge, expected_rp_id=rp_id,
                                           expected_origin=origin, credential_public_key=key.public_key,
                                           credential_current_sign_count=key.sign_count, require_user_verification=True)
    except Exception as exc:
        db.commit()
        raise Forbidden("The passkey couldn't be verified.", code="passkey_failed") from exc
    key.sign_count, key.last_used_at = v.new_sign_count, _now()
    db.flush()
    _unlocked(db, admin, f"the passkey “{key.name}”", request)


def list_passkeys(db: Session, admin_id: uuid.UUID) -> list[dict]:
    return [{"id": k.id, "name": k.name, "created_at": k.created_at, "last_used_at": k.last_used_at}
            for k in db.scalars(select(AdminPasskey).where(AdminPasskey.user_id == admin_id)
                                .order_by(AdminPasskey.created_at))]


def remove_passkey(db: Session, admin: CurrentUser, passkey_id: uuid.UUID, request: Request) -> None:
    key = db.scalar(select(AdminPasskey).where(AdminPasskey.id == passkey_id, AdminPasskey.user_id == admin.id))
    if key is None:
        raise NotFound("Passkey not found")
    name = key.name
    db.delete(key)
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="admin.passkey_removed",
                 target_type="passkey", target_id=str(passkey_id), ip=client_ip(request))
    db.commit()
    _alert(db, admin, f"The passkey “{name}” was removed from your admin account", request)


# ------------------------------------------------------------------ recovery codes
def recovery_codes_left(db: Session, admin_id: uuid.UUID) -> int:
    return len(db.scalars(select(AdminRecoveryCode.id).where(AdminRecoveryCode.user_id == admin_id,
                                                             AdminRecoveryCode.used_at.is_(None))).all())


def new_recovery_codes(db: Session, admin: CurrentUser, request: Request) -> list[str]:
    """Replace all recovery codes; the new ones are shown ONCE (only keyed hashes are stored)."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    codes = ["".join(secrets.choice(alphabet) for _ in range(10)) for _ in range(RECOVERY_CODES)]
    db.execute(delete(AdminRecoveryCode).where(AdminRecoveryCode.user_id == admin.id))
    db.add_all(AdminRecoveryCode(user_id=admin.id, code_hash=blind_index(c, "admin.recovery")) for c in codes)
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="admin.recovery_codes_created",
                 ip=client_ip(request))
    db.commit()
    _alert(db, admin, "New admin recovery codes were created (old ones no longer work)", request)
    return [f"{c[:5]}-{c[5:]}" for c in codes]


# ------------------------------------------------------------------ status + alerts
def status(db: Session, admin: CurrentUser) -> dict:
    session = _session(db, admin)
    user = db.get_one(User, admin.id)
    return {
        "enabled": user.totp_enabled_at is not None,           # authenticator set up
        "verified": lock_state(session) == "unlocked",
        "state": lock_state(session),
        "passkeys": len(list_passkeys(db, admin.id)),
        "recovery_codes_left": recovery_codes_left(db, admin.id),
        "idle_minutes": settings.admin_idle_minutes,
        "two_step_required": settings.admin_require_two_step,
        "password_unlock": can_unlock_with_password(db, admin),
        "can_setup": can_start_setup(db, admin),
    }


def _alert(db: Session, admin: CurrentUser, what: str, request: Request) -> None:
    """Email the admin about every unlock and credential change (a stolen login gets noticed)."""
    from app.modules.admin.audit import anonymize_ip
    from app.modules.notifications.services import email_service

    user = db.get(User, admin.id)
    if not user or not user.email:
        return
    agent = request.headers.get("user-agent", "")
    browser = next((b for b in ("Edg", "Firefox", "Chrome", "Safari") if b in agent), "a browser").replace("Edg", "Edge")
    system = next((s for s in ("Android", "iPhone", "iPad", "Windows", "Mac OS", "Linux") if s in agent), "an unknown system")
    network = anonymize_ip(client_ip(request)) or "unknown"
    when = _now().strftime("%d %b %Y, %H:%M UTC")
    text = (f"{what}.\n\nWhen: {when}\nFrom: {browser} on {system.replace('Mac OS', 'Mac')}\nNetwork: {network}\n\n"
            "If this wasn't you, change your password now and remove unknown passkeys in Admin → Security.")
    html = "<p>" + text.replace("\n\n", "</p><p>").replace("\n", "<br>") + "</p>"
    email_service.send(user.email, "ForYou admin security alert", text, html)
