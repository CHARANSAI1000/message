"""Admin portal: integration settings (email, sign-in, notifications, call relay, weather).

Values are validated, stored encrypted (app/core/runtime_config.py) and take effect within seconds.
Secrets are write-only. Every change is audited by setting name only — never the value.
"""

import base64
import secrets

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy.orm import Session

from app.core import runtime_config as rc
from app.core.exceptions import InvalidInput
from app.modules.accounts.models.user import User
from app.modules.accounts.services.session_service import CurrentUser
from app.modules.admin import audit
from app.modules.notifications.services import email_service


def describe() -> list[dict]:
    return rc.describe()


def save(db: Session, admin: CurrentUser, values: dict[str, str], ip: str) -> list[dict]:
    try:
        changed = rc.set_values(db, values, admin.id)
    except rc.InvalidSetting as exc:
        db.rollback()
        raise InvalidInput(str(exc), code="invalid_setting") from exc
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="config.changed",
                 target_type="config", details={"settings": sorted(changed)}, ip=ip)
    db.commit()
    rc.invalidate()
    return rc.describe()


def clear(db: Session, admin: CurrentUser, key: str, ip: str) -> list[dict]:
    try:
        rc.clear(db, key)
    except rc.InvalidSetting as exc:
        raise InvalidInput(str(exc), code="invalid_setting") from exc
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="config.cleared",
                 target_type="config", target_id=key, ip=ip)
    db.commit()
    rc.invalidate()
    return rc.describe()


def _vapid_pair() -> dict[str, str]:
    """Web Push (VAPID, RFC 8292) key pair — the standard requires P-256."""
    key = ec.generate_private_key(ec.SECP256R1())  # nosemgrep
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()  # noqa: E731
    return {"push.vapid_public_key": b64(public),
            "push.vapid_private_key": b64(key.private_numbers().private_value.to_bytes(32, "big"))}


GENERATORS = {
    "vapid": _vapid_pair,
    "turn-secret": lambda: {"calls.turn_shared_secret": secrets.token_urlsafe(48)},
}


def generate(db: Session, admin: CurrentUser, what: str, ip: str) -> list[dict]:
    """Create fresh keys server-side (they never pass through the browser) and save them."""
    make = GENERATORS.get(what)
    if make is None:
        raise InvalidInput("Unknown generator", code="unknown_generator")
    values = make()
    rc.set_values(db, values, admin.id)
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="config.generated",
                 target_type="config", target_id=what, details={"settings": sorted(values)}, ip=ip)
    db.commit()
    rc.invalidate()
    return rc.describe()


def send_test_email(db: Session, admin: CurrentUser, ip: str) -> dict:
    """Send a test email to the admin's own address with the current settings; report a safe error."""
    account = db.get_one(User, admin.id)
    if not account.email:
        raise InvalidInput("Your admin account has no email address.", code="no_email")
    if not rc.email_delivery_enabled():
        raise InvalidInput("Email isn't set up yet: choose a service and fill in its fields.", code="email_not_configured")
    ok, error = True, ""
    try:
        email_service.deliver(account.email, "ForYou test email",
                              "This is a test from your platform's admin portal. Email works.",
                              "<p>This is a test from your platform's admin portal. <strong>Email works.</strong></p>")
    except Exception as exc:  # report the kind of failure without leaking server internals
        ok, error = False, _safe_error(exc)
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action="config.test_email",
                 target_type="config", details={"ok": ok}, ip=ip)
    db.commit()
    return {"ok": ok, "error": error, "sent_to": _mask(account.email)}


def _safe_error(exc: Exception) -> str:
    name = type(exc).__name__
    hints = {
        "SMTPAuthenticationError": "The SMTP server rejected the username or password (Gmail needs an App Password).",
        "HTTPError": "The email service rejected the request — check the API key and the verified sender.",
        "gaierror": "The SMTP server name couldn't be found.",
        "TimeoutError": "The email server didn't answer in time.",
        "ConnectionRefusedError": "The email server refused the connection (check host and port).",
    }
    return hints.get(name, f"Sending failed ({name}).")


def _mask(email: str) -> str:
    local, _, domain = email.partition("@")
    return (local[:1] + "***" + local[-1:] if len(local) > 2 else local[:1] + "***") + "@" + domain
