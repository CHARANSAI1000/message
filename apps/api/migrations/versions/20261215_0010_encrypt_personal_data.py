"""encrypt personal data at rest; blind indexes for email lookups; anonymize audit IPs

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-15

Existing rows are converted in place: each personal column gets an encrypted copy, every row is
encrypted with the current DATA_ENCRYPTION_KEYS key, then the old column is dropped (its plaintext
indexes/constraints go with it). Needs the same keys the app runs with.
"""
import hashlib
import json
import ipaddress
import struct
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.core import crypto

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, column, kind, nullable)   kind: text | bytes | float
COLUMNS = [
    ("users", "email", "text", True),
    ("users", "avatar", "bytes", True),
    ("sessions", "user_agent", "text", False),
    ("devices", "name", "text", False),
    ("devices", "model", "text", False),
    ("devices", "app_version", "text", False),
    ("devices", "lost_message", "text", False),
    ("devices", "lost_contact", "text", False),
    ("weather_locations", "name", "text", False),
    ("weather_locations", "latitude", "float", False),
    ("weather_locations", "longitude", "float", False),
    ("support_cases", "identifier", "text", False),
    ("support_cases", "device_name", "text", False),
    ("support_cases", "last_used", "text", False),
    ("support_cases", "fir_number", "text", False),
    ("support_cases", "contact_email", "text", False),
]


def _to_bytes(value, kind):
    if kind == "text":
        return str(value).encode()
    if kind == "float":
        return struct.pack(">d", float(value))
    return bytes(value)


def _from_bytes(data, kind):
    if kind == "text":
        return data.decode()
    if kind == "float":
        return struct.unpack(">d", data)[0]
    return data


def _swap(table, column, nullable, new_type, convert):
    """Add <column>__new, fill it row by row with convert(old value), drop the old column, rename."""
    conn = op.get_bind()
    tmp = f"{column}__new"
    op.add_column(table, sa.Column(tmp, new_type, nullable=True))
    # Table/column names come only from the fixed COLUMNS list above (never user input); values are bound.
    rows = conn.execute(sa.text(f"SELECT ctid, {column} FROM {table} WHERE {column} IS NOT NULL")).all()  # nosemgrep
    for ctid, value in rows:
        conn.execute(sa.text(f"UPDATE {table} SET {tmp} = :v WHERE ctid = :c"),  # nosemgrep
                     {"v": convert(value), "c": ctid})
    op.drop_column(table, column)
    op.alter_column(table, tmp, new_column_name=column, nullable=nullable)


def upgrade() -> None:
    conn = op.get_bind()

    # ---- users: blind index for email lookups/uniqueness; keyed contact-match hash
    op.add_column("users", sa.Column("email_index", sa.LargeBinary(), nullable=True))
    for uid, email in conn.execute(sa.text("SELECT id, email FROM users WHERE email IS NOT NULL")).all():
        e = email.strip().lower()
        conn.execute(sa.text("UPDATE users SET email_index = :i, email_hash = :h WHERE id = :id"), {
            "i": crypto.blind_index(e, "users.email"),
            "h": crypto.blind_index(hashlib.sha256(e.encode()).digest(), "users.email_hash"),
            "id": uid,
        })

    # ---- encrypt every personal column
    for table, column, kind, nullable in COLUMNS:
        context = f"{table}.{column}"
        _swap(table, column, nullable, sa.LargeBinary(),
              lambda v, k=kind, c=context: crypto.encrypt(_to_bytes(v, k), c))
    op.create_unique_constraint(op.f("uq_users_email_index"), "users", ["email_index"])

    # ---- email codes: keep only a blind index of the address
    op.add_column("email_codes", sa.Column("email_index", sa.LargeBinary(), nullable=True))
    for cid, email in conn.execute(sa.text("SELECT id, email FROM email_codes")).all():
        conn.execute(sa.text("UPDATE email_codes SET email_index = :i WHERE id = :id"),
                     {"i": crypto.blind_index(email.strip().lower(), "users.email"), "id": cid})
    op.drop_column("email_codes", "email")
    op.alter_column("email_codes", "email_index", nullable=False)
    op.create_index("ix_email_codes_email_index_purpose", "email_codes", ["email_index", "purpose"])

    # ---- audit log: shorten stored IPs, remove emails from details (append-only lock paused only here)
    op.execute("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change")
    for aid, ip, details in conn.execute(sa.text("SELECT id, ip, details FROM audit_log")).all():
        short = ""
        try:
            addr = ipaddress.ip_address((ip or "").strip())
            short = str(ipaddress.ip_network(f"{addr}/{24 if addr.version == 4 else 48}", strict=False).network_address)
        except ValueError:
            pass
        clean = {k: v for k, v in (details or {}).items() if k != "email"}
        conn.execute(sa.text("UPDATE audit_log SET ip = :ip, details = CAST(:d AS json) WHERE id = :id"),
                     {"ip": short, "d": json.dumps(clean), "id": aid})
    op.execute("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_change")


def downgrade() -> None:
    conn = op.get_bind()
    op.drop_index("ix_email_codes_email_index_purpose", table_name="email_codes")
    op.add_column("email_codes", sa.Column("email", sa.Text(), nullable=True))
    op.execute("DELETE FROM email_codes")  # codes are short-lived; addresses can't be recovered from the index
    op.alter_column("email_codes", "email", nullable=False)
    op.drop_column("email_codes", "email_index")
    op.create_index("ix_email_codes_email_purpose", "email_codes", ["email", "purpose"])

    op.drop_constraint(op.f("uq_users_email_index"), "users", type_="unique")
    for table, column, kind, nullable in reversed(COLUMNS):
        context = f"{table}.{column}"
        sql_type = {"text": sa.Text(), "bytes": sa.LargeBinary(), "float": sa.Float()}[kind]
        _swap(table, column, nullable, sql_type,
              lambda v, k=kind, c=context: _from_bytes(crypto.decrypt(bytes(v), c), k))
    for uid, email in conn.execute(sa.text("SELECT id, email FROM users WHERE email IS NOT NULL")).all():
        conn.execute(sa.text("UPDATE users SET email_hash = :h WHERE id = :id"),
                     {"h": hashlib.sha256(email.encode()).digest(), "id": uid})
    op.drop_column("users", "email_index")
    op.create_unique_constraint(op.f("uq_users_email"), "users", ["email"])
    op.create_check_constraint(op.f("ck_users_email_lowercase"), "users", "email IS NULL OR email = lower(email)")
    op.execute("ALTER TABLE sessions ALTER COLUMN user_agent SET DEFAULT ''")
    for table, column in [("devices", "model"), ("devices", "app_version"), ("devices", "lost_message"),
                          ("devices", "lost_contact"), ("support_cases", "last_used")]:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN {column} SET DEFAULT ''")
    op.create_check_constraint(op.f("ck_devices_name_length"), "devices", "char_length(name) BETWEEN 1 AND 60")
    op.create_check_constraint(op.f("ck_weather_locations_name_length"), "weather_locations", "char_length(name) BETWEEN 1 AND 120")
    op.create_check_constraint(op.f("ck_weather_locations_latitude_range"), "weather_locations", "latitude BETWEEN -90 AND 90")
    op.create_check_constraint(op.f("ck_weather_locations_longitude_range"), "weather_locations", "longitude BETWEEN -180 AND 180")
