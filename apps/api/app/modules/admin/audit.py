"""Append-only audit trail of admin and support actions.

Privacy: IP addresses are shortened before they're stored (IPv4 /24, IPv6 /48) — enough to see which
network an action came from, not enough to identify a person. Don't put emails or other personal data in
`details`; use ids.
"""

import ipaddress
import uuid

from sqlalchemy.orm import Session

from app.modules.admin.models import AuditEntry


def anonymize_ip(ip: str) -> str:
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return ""
    prefix = 24 if addr.version == 4 else 48
    return str(ipaddress.ip_network(f"{addr}/{prefix}", strict=False).network_address)


def record(db: Session, *, actor_id: uuid.UUID | None, actor_label: str, action: str, target_type: str = "",
           target_id: str = "", details: dict | None = None, ip: str = "") -> None:
    """Add an entry to the current transaction (the caller commits with its own change)."""
    db.add(AuditEntry(actor_id=actor_id, actor_label=actor_label[:120], action=action, target_type=target_type,
                      target_id=str(target_id)[:80], details=details or {}, ip=anonymize_ip(ip) if ip else ""))
