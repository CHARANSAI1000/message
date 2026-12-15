"""Feature switches: the admin turns whole platform services on or off.

Checks are cached briefly in each process (FEATURE_CACHE_SECONDS) so they cost nothing per request;
a change reaches every instance within that time.
"""

import threading
import time

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.exceptions import AppError

FEATURES: dict[str, dict] = {
    "messenger": {"label": "Messenger", "description": "Chats, calls, contacts, photos and voice messages.", "default": True},
    "weather": {"label": "Weather & solar", "description": "Forecasts, solar estimates, cyclone and hazard information.", "default": True},
    "devices": {"label": "Find My Device", "description": "Locate, ring, lost mode and erase for users' devices.", "default": True},
    "support": {"label": "Stolen phone support", "description": "Public form for owners who lost their only device; handled by the admin.", "default": True},
    "mcp": {"label": "MCP server", "description": "Outside AI assistants can use our services after the user approves.", "default": False},
}
FEATURE_CACHE_SECONDS = 10

_lock = threading.Lock()
_cache: tuple[float, dict[str, bool]] | None = None


class FeatureDisabled(AppError):
    status_code = 403


def current() -> dict[str, bool]:
    global _cache
    with _lock:
        if _cache and _cache[0] > time.monotonic():
            return dict(_cache[1])
    from app.modules.admin.models import PlatformFeature

    values = {key: meta["default"] for key, meta in FEATURES.items()}
    with SessionLocal() as db:
        for row in db.scalars(select(PlatformFeature)):
            if row.key in values:
                values[row.key] = row.enabled
    with _lock:
        _cache = (time.monotonic() + FEATURE_CACHE_SECONDS, values)
    return dict(values)


def is_enabled(key: str) -> bool:
    return current().get(key, False)


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def require(key: str):
    """FastAPI dependency: 403 `feature_disabled` while the admin has this service switched off."""

    def check() -> None:
        if not is_enabled(key):
            raise FeatureDisabled(f"{FEATURES[key]['label']} is turned off by the administrator.",
                                  code="feature_disabled", extra={"feature": key})

    return Depends(check)


def set_enabled(db: Session, key: str, enabled: bool, actor_id) -> None:
    from sqlalchemy import func
    from sqlalchemy.dialects.postgresql import insert

    from app.modules.admin.models import PlatformFeature

    db.execute(insert(PlatformFeature).values(key=key, enabled=enabled, updated_by=actor_id)
               .on_conflict_do_update(index_elements=["key"], set_={"enabled": enabled, "updated_by": actor_id,
                                                                    "updated_at": func.now()}))
    invalidate()
