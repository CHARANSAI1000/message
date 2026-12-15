"""Append-only audit trail of admin and support actions."""

import uuid

from sqlalchemy.orm import Session

from app.modules.admin.models import AuditEntry


def record(db: Session, *, actor_id: uuid.UUID | None, actor_label: str, action: str, target_type: str = "",
           target_id: str = "", details: dict | None = None, ip: str = "") -> None:
    """Add an entry to the current transaction (the caller commits with its own change)."""
    db.add(AuditEntry(actor_id=actor_id, actor_label=actor_label[:120], action=action, target_type=target_type,
                      target_id=str(target_id)[:80], details=details or {}, ip=ip[:64]))
