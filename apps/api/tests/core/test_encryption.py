"""Encryption at rest: the raw database must not reveal personal data; lookups, rotation and integrity work."""

import base64
import hashlib
import os

import pytest
from sqlalchemy import select

from app.core import crypto
from app.core.config import Settings, settings
from app.core.database import SessionLocal
from app.core.rekey import rekey
from app.modules.accounts.models.user import User
from app.modules.admin import audit
from app.modules.admin.models import AuditEntry
from app.modules.weather.models import WeatherLocation
from tests.conftest import PASSWORD, make_client, register, sql

def raw_contains(table: str, needle: str) -> bool:
    """True if `needle` appears anywhere in the raw stored bytes of the table (as text or bytes)."""
    rows = sql(f"SELECT * FROM {table}")
    return any(needle.encode() in (bytes(v) if isinstance(v, (bytes, memoryview)) else str(v).encode())
               for row in rows for v in row if v is not None)


# ---------------------------------------------------------------- nothing personal is readable in the database
def test_personal_data_is_not_readable_in_raw_database():
    c, me = register("priyanka")
    r = c.put("/api/v1/devices/self", json={"install_id": "i" * 24, "name": "Priyanka's Pixel", "platform": "android",
                                            "model": "Pixel 9 Pro", "app_version": "1.2.3"})
    assert r.status_code == 200, r.text  # saved — so "not in the database" below really means "not readable"
    r = c.post("/api/v1/weather/locations", json={"name": "Grandma House Guntur", "latitude": 16.3067, "longitude": 80.4365})
    assert r.status_code == 201, r.text
    assert sql("SELECT count(*) FROM devices")[0][0] == 1 and sql("SELECT count(*) FROM sessions")[0][0] >= 1

    assert not raw_contains("users", "priyanka@example.com")
    assert not raw_contains("email_codes", "priyanka@example.com")
    assert not raw_contains("sessions", "python-httpx") and not raw_contains("sessions", "testclient")
    assert not raw_contains("devices", "Priyanka's Pixel") and not raw_contains("devices", "Pixel 9 Pro")
    assert not raw_contains("weather_locations", "Grandma House")
    # coordinates are not stored as numbers either
    assert sql("SELECT pg_typeof(latitude)::text FROM weather_locations LIMIT 1")[0][0] == "bytea"

    # …while the app still reads everything normally
    assert c.get("/api/v1/auth/me").json()["email"] == "priyanka@example.com"
    names = [p["name"] for p in c.get("/api/v1/weather/locations").json()]
    assert "Grandma House Guntur" in names


def test_email_lookup_is_case_insensitive_and_unique():
    register("ravi")
    r = make_client().post("/api/v1/auth/login", json={"identifier": "  RAVI@Example.com ", "password": PASSWORD})
    assert r.status_code == 200
    dup = make_client().post("/api/v1/auth/register", json={"email": "Ravi@EXAMPLE.com", "username": "ravi2",
                                                            "password": PASSWORD})
    assert dup.status_code == 409


def test_contact_discovery_uses_keyed_hash():
    alice_c, _ = register("alice")
    register("bob")
    plain_sha = hashlib.sha256(b"bob@example.com").digest()
    stored = sql("SELECT email_hash FROM users WHERE username = 'bob'")[0][0]
    assert bytes(stored) != plain_sha  # a leaked table can't be matched against a list of emails
    found = alice_c.post("/api/v1/contacts/discover", json={"hashes": [plain_sha.hex()]})
    assert [u["username"] for u in found.json()] == ["bob"]


def test_support_case_details_are_encrypted():
    register("asha")
    r = make_client().post("/api/v1/support/cases", json={
        "identifier": "asha@example.com", "device_name": "Asha phone", "last_used": "yesterday",
        "fir_number": "FIR/HYD/2026/7781", "contact_email": "helper@example.org"})
    assert r.status_code == 202
    assert sql("SELECT count(*) FROM support_cases")[0][0] == 1
    for secret in ("FIR/HYD/2026/7781", "helper@example.org", "asha@example.com", "Asha phone"):
        assert not raw_contains("support_cases", secret)


# ---------------------------------------------------------------- integrity
def test_tampered_or_moved_ciphertext_is_rejected():
    blob = crypto.encrypt(b"secret", "users.email")
    assert crypto.decrypt(blob, "users.email") == b"secret"
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(blob, "devices.name")  # moved to another column
    tampered = blob[:-1] + bytes([blob[-1] ^ 1])
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(tampered, "users.email")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(b"plain text", "users.email")


def test_blind_index_is_keyed():
    a = crypto.blind_index("x@example.com", "users.email")
    assert a == crypto.blind_index("x@example.com", "users.email")
    assert a != hashlib.sha256(b"x@example.com").digest()
    assert a != crypto.blind_index("x@example.com", "other.purpose")


# ---------------------------------------------------------------- key rotation
@pytest.fixture
def rotated_keys(monkeypatch):
    old = settings.data_encryption_keys
    base = old or f"1:{base64.b64encode(hashlib.sha256(b'foryou-dev-data-v1').digest()).decode()}"
    new = base64.b64encode(os.urandom(32)).decode()
    yield lambda: (monkeypatch.setattr(settings, "data_encryption_keys", f"{base},2:{new}"), crypto.reset_cache()), \
        lambda: (monkeypatch.setattr(settings, "data_encryption_keys", f"2:{new}"), crypto.reset_cache())
    monkeypatch.setattr(settings, "data_encryption_keys", old)
    crypto.reset_cache()


def test_key_rotation_reencrypts_everything(rotated_keys):
    add_new_key, drop_old_key = rotated_keys
    c, _ = register("kiran")
    c.post("/api/v1/weather/locations", json={"name": "Office", "latitude": 17.44, "longitude": 78.35})

    add_new_key()
    pending = rekey(dry_run=True)
    assert pending["users"] >= 1 and pending["weather_locations"] >= 1
    rekey()
    assert sum(rekey(dry_run=True).values()) == 0  # everything on version 2 now

    drop_old_key()  # version 1 removed: data must still be readable
    with SessionLocal() as db:
        assert db.scalar(select(User).where(User.username == "kiran")).email == "kiran@example.com"
        assert {p.name for p in db.scalars(select(WeatherLocation))} >= {"Office"}


# ---------------------------------------------------------------- audit privacy and production config
def test_audit_log_stores_shortened_ips():
    with SessionLocal() as db:
        audit.record(db, actor_id=None, actor_label="t", action="test.v4", ip="117.213.217.81")
        audit.record(db, actor_id=None, actor_label="t", action="test.v6", ip="2401:4900:1c8a:5d2e:a1b2:c3d4:e5f6:7788")
        audit.record(db, actor_id=None, actor_label="t", action="test.bad", ip="not-an-ip")
        db.commit()
        ips = {e.action: e.ip for e in db.scalars(select(AuditEntry).where(AuditEntry.action.like("test.%")))}
    assert ips == {"test.v4": "117.213.217.0", "test.v6": "2401:4900:1c8a::", "test.bad": ""}


def test_production_requires_data_keys():
    base = dict(environment="production", database_url="postgresql://x@y/z", public_origin="https://a.b",
                smtp_host="smtp.example.com", location_encryption_key="k", web_concurrency=1)
    with pytest.raises(ValueError, match="DATA_ENCRYPTION_KEYS"):
        Settings(**base, data_encryption_keys="", data_index_key="")
    Settings(**base, data_encryption_keys="1:" + crypto.new_key(), data_index_key=crypto.new_key())

