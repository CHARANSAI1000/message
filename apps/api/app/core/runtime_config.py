"""Runtime configuration managed in the super admin portal (encrypted in the database).

Only what the server needs to START lives in .env (database, encryption keys, public origin, admin
email, Redis). Integrations — email, Google sign-in, push notifications, call relay, IMD — are set in
the admin portal and stored in `platform_config`, each value encrypted with DATA_ENCRYPTION_KEYS.

Reading: `get("email.smtp_host")` → portal value if set, else the old .env value (so nothing breaks while
moving settings out of .env), else the default. Values are cached per process for CACHE_SECONDS; a change
reaches every instance within that time (and the instance that saved it, immediately).

Secrets are write-only: the admin API never returns them, only whether they're set and their last 4 characters.
"""

import json
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import Text, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.config import settings
from app.core.encrypted_types import EncryptedText
from app.core.orm import Base

CACHE_SECONDS = 10


class PlatformConfig(Base):
    """One portal-managed setting. The value is encrypted at rest."""

    __tablename__ = "platform_config"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(EncryptedText("platform_config.value"))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    updated_by: Mapped[uuid.UUID | None]  # no FK: survives account deletion, like the audit log


# ------------------------------------------------------------------ definitions
class InvalidSetting(ValueError):
    pass


def _https_or_empty(v: str) -> str:
    if v and not v.startswith("https://"):
        raise InvalidSetting("Must start with https://")
    return v


def _email(v: str) -> str:
    if v and not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s.]{2,63}", v):
        raise InvalidSetting("Enter a valid email address")
    return v.lower()


def _port(v: str) -> str:
    if v and (not v.isdigit() or not 1 <= int(v) <= 65535):
        raise InvalidSetting("Enter a port number (1–65535)")
    return v


def _turn_list(v: str) -> str:
    urls = [u.strip() for u in v.split(",") if u.strip()]
    for u in urls:
        if not re.fullmatch(r"turns?:[A-Za-z0-9.\-\[\]:]+(\?transport=(udp|tcp))?", u):
            raise InvalidSetting(f"Not a TURN address: {u[:60]} (expected turn:host:3478?transport=udp)")
    return ",".join(urls)


def _min_len(n: int):
    def check(v: str) -> str:
        if v and len(v) < n:
            raise InvalidSetting(f"Must be at least {n} characters")
        return v
    return check


def _fcm_json(v: str) -> str:
    if not v:
        return v
    import base64
    text = v.strip()
    try:
        data = json.loads(text if text.startswith("{") else base64.b64decode(text).decode())
    except Exception as exc:
        raise InvalidSetting("Paste the Firebase service-account JSON file") from exc
    missing = [k for k in ("project_id", "client_email", "private_key", "token_uri") if not data.get(k)]
    if missing or data.get("type") != "service_account":
        raise InvalidSetting("That isn't a Firebase service-account file (missing: " + ", ".join(missing or ["type"]) + ")")
    if data["token_uri"] != "https://oauth2.googleapis.com/token":
        raise InvalidSetting("Unexpected token_uri in the service-account file")
    return json.dumps(data, separators=(",", ":"))


@dataclass(frozen=True)
class Setting:
    key: str
    section: str
    label: str
    env: str | None = None          # legacy .env fallback (settings attribute)
    secret: bool = False
    kind: str = "text"              # text | choice | textarea
    choices: tuple[str, ...] = ()
    help: str = ""
    default: str = ""
    max_len: int = 500
    validate: object = field(default=None, compare=False)


SECTIONS = {
    "email": ("Email", "Sign-up, sign-in and security codes are sent by email. Brevo works on hosts that block SMTP."),
    "signin": ("Sign-in", "Optional ways to sign in."),
    "push": ("Notifications", "Ring and notify when the app is closed."),
    "calls": ("Call relay", "Our own TURN relay so calls work on mobile data and strict networks."),
    "weather": ("Weather", "Official India Meteorological Department data (optional)."),
}

DEFINITIONS: dict[str, Setting] = {s.key: s for s in [
    Setting("email.provider", "email", "Email service", "email_provider", kind="choice", choices=("brevo", "smtp"),
            default="smtp", help="brevo = HTTPS API (free 300/day); smtp = e.g. Gmail with an App Password"),
    Setting("email.brevo_api_key", "email", "Brevo API key", "brevo_api_key", secret=True, validate=_min_len(20)),
    Setting("email.smtp_host", "email", "SMTP server", "smtp_host", help="e.g. smtp.gmail.com", max_len=200),
    Setting("email.smtp_port", "email", "SMTP port", "smtp_port", default="587", validate=_port, max_len=5),
    Setting("email.smtp_username", "email", "SMTP username", "smtp_username", max_len=200),
    Setting("email.smtp_password", "email", "SMTP password / App Password", "smtp_password", secret=True),
    Setting("email.from_email", "email", "Sender address", "smtp_from_email", validate=_email, max_len=254),
    Setting("email.from_name", "email", "Sender name", "smtp_from_name", default="ForYou", max_len=60),
    Setting("signin.google_client_id", "signin", "Google client ID", "google_client_id",
            help="OAuth web client ID; leave empty to hide Google sign-in", max_len=200),
    Setting("push.vapid_public_key", "push", "Web Push public key", "vapid_public_key", max_len=200,
            help="Use Generate — changing keys signs every browser out of notifications"),
    Setting("push.vapid_private_key", "push", "Web Push private key", "vapid_private_key", secret=True, max_len=200),
    Setting("push.vapid_subject", "push", "Web Push contact", "vapid_subject", default="mailto:admin@example.com",
            max_len=200),
    Setting("push.fcm_service_account_json", "push", "Firebase service account (Android/iPhone app)",
            "fcm_service_account_json", secret=True, kind="textarea", validate=_fcm_json, max_len=10_000),
    Setting("calls.turn_servers", "calls", "Relay addresses", "turn_servers", validate=_turn_list, max_len=1000,
            help="Comma-separated, e.g. turn:turn.example.com:3478?transport=udp,turn:turn.example.com:3478?transport=tcp"),
    Setting("calls.turn_shared_secret", "calls", "Relay shared secret", "turn_shared_secret", secret=True,
            validate=_min_len(32), help="Same value as coturn's static-auth-secret; use Generate"),
    Setting("weather.imd_api_authorization_header", "weather", "IMD API key", "imd_api_authorization_header",
            secret=True, max_len=1000),
    Setting("weather.imd_api_auth_header_name", "weather", "IMD key header name", "imd_api_auth_header_name",
            default="Authorization", max_len=60),
]}


# ------------------------------------------------------------------ reading (cached)
_lock = threading.Lock()
_cache: tuple[float, dict[str, str]] | None = None


def _db_values() -> dict[str, str]:
    global _cache
    with _lock:
        if _cache and _cache[0] > time.monotonic():
            return _cache[1]
    from app.core.database import SessionLocal

    with SessionLocal() as db:
        values = {row.key: row.value for row in db.scalars(select(PlatformConfig))}
    with _lock:
        _cache = (time.monotonic() + CACHE_SECONDS, values)
    return values


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def source(key: str) -> str:
    """'portal', 'env' (legacy .env value) or 'default'."""
    if key in _db_values():
        return "portal"
    d = DEFINITIONS[key]
    if d.env and str(getattr(settings, d.env, "") or "").strip():
        return "env"
    return "default"


def get(key: str) -> str:
    d = DEFINITIONS[key]
    values = _db_values()
    if key in values:
        return values[key]
    if d.env:
        legacy = getattr(settings, d.env, None)
        if legacy not in (None, ""):
            return str(legacy)
    return d.default


def get_int(key: str) -> int:
    value = get(key)
    return int(value) if value.isdigit() else int(DEFINITIONS[key].default or 0)


# ---- derived helpers used across modules
def email_provider() -> str:
    return get("email.provider").lower()


def email_delivery_enabled() -> bool:
    return bool(get("email.brevo_api_key")) if email_provider() == "brevo" else bool(get("email.smtp_host"))


def push_enabled() -> bool:
    return bool(get("push.vapid_public_key") and get("push.vapid_private_key"))


# ------------------------------------------------------------------ writing (admin portal)
def set_values(db: Session, values: dict[str, str], actor_id: uuid.UUID | None) -> list[str]:
    """Validate and store settings (in the caller's transaction). Returns the keys changed."""
    changed = []
    for key, raw in values.items():
        d = DEFINITIONS.get(key)
        if d is None:
            raise InvalidSetting(f"Unknown setting: {key}")
        value = (raw or "").strip()
        if len(value) > d.max_len:
            raise InvalidSetting(f"{d.label}: too long")
        if d.kind == "choice" and value and value not in d.choices:
            raise InvalidSetting(f"{d.label}: choose one of {', '.join(d.choices)}")
        if d.validate and value:
            try:
                value = d.validate(value)  # type: ignore[operator]
            except InvalidSetting as exc:
                raise InvalidSetting(f"{d.label}: {exc}") from exc
        db.execute(insert(PlatformConfig).values(key=key, value=value, updated_by=actor_id)
                   .on_conflict_do_update(index_elements=["key"],
                                          set_={"value": value, "updated_by": actor_id, "updated_at": func.now()}))
        changed.append(key)
    invalidate()
    return changed


def clear(db: Session, key: str) -> None:
    if key not in DEFINITIONS:
        raise InvalidSetting(f"Unknown setting: {key}")
    db.query(PlatformConfig).filter(PlatformConfig.key == key).delete()
    invalidate()


def describe() -> list[dict]:
    """Portal view of every setting. Secrets: never the value — only whether set and the last 4 characters."""
    out = []
    for section, (title, intro) in SECTIONS.items():
        fields = []
        for d in (x for x in DEFINITIONS.values() if x.section == section):
            value = get(d.key)
            fields.append({
                "key": d.key, "label": d.label, "help": d.help, "secret": d.secret, "kind": d.kind,
                "choices": list(d.choices), "source": source(d.key), "has_value": bool(value),
                "value": None if d.secret else value,
                "preview": ("••••" + value[-4:]) if d.secret and len(value) >= 12 else ("••••" if d.secret and value else ""),
            })
        out.append({"section": section, "title": title, "intro": intro, "fields": fields})
    return out
