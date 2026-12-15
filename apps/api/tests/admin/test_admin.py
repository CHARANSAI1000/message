"""Admin console: one admin from .env, authenticator two-step, feature switches, users, audit log."""

import time

import pytest

from app.core.config import settings
from app.core.database import SessionLocal
from app.modules.admin import totp
from app.modules.admin.service import ensure_admin
from sqlalchemy import select

from app.modules.accounts.models.user import User
from tests.conftest import PASSWORD, make_client, register, sql


def make_admin(monkeypatch, username="boss"):
    c, me = register(username)
    monkeypatch.setattr(settings, "admin_email", f"{username}@example.com")
    with SessionLocal() as db:
        ensure_admin(db)
    return c, me


def two_step(c) -> str:
    secret = c.post("/api/v1/admin/two-step/setup").json()["secret"]
    code = totp._code(secret, int(time.time() // 30))
    assert c.post("/api/v1/admin/two-step/verify", json={"code": code}).status_code == 204
    return secret


# ---------------------------------------------------------------- who is admin
def test_admin_comes_only_from_env_and_others_are_demoted(monkeypatch):
    make_admin(monkeypatch)
    _, other = register("other")
    sql(f"UPDATE users SET role = 'admin' WHERE id = '{other['id']}'")  # e.g. a stray/injected admin
    with SessionLocal() as db:
        ensure_admin(db)
    roles = dict(sql("SELECT username, role FROM users"))
    assert roles == {"boss": "admin", "other": "user"}
    actions = [r[0] for r in sql("SELECT action FROM audit_log ORDER BY id")]
    assert actions == ["admin.granted", "admin.revoked"]


def test_admin_account_created_from_env_with_hashed_password(monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "owner@example.com")
    monkeypatch.setattr(settings, "admin_password", "a very long admin password")
    with SessionLocal() as db:
        ensure_admin(db)
    row = sql("SELECT username, role, password_hash, email_verified_at IS NOT NULL FROM users")[0]
    assert row[0] == "owner" and row[1] == "admin" and row[3] is True
    assert row[2].startswith("$argon2") and "a very long" not in row[2]
    c = make_client()
    assert c.post("/api/v1/auth/login", json={"identifier": "owner", "password": "a very long admin password"}).status_code == 200


def test_me_reports_role(monkeypatch):
    c, _ = make_admin(monkeypatch)
    assert c.get("/api/v1/auth/me").json()["role"] == "admin"
    u, _ = register("plain")
    assert u.get("/api/v1/auth/me").json()["role"] == "user"


# ---------------------------------------------------------------- two-step
def test_console_requires_admin_and_authenticator_code(monkeypatch):
    u, _ = register("plain")
    assert u.get("/api/v1/admin/features").json()["code"] == "not_admin"
    assert u.post("/api/v1/admin/two-step/setup").json()["code"] == "not_admin"

    c, _ = make_admin(monkeypatch)
    assert c.get("/api/v1/admin/features").json()["code"] == "admin_two_step_required"
    secret = c.post("/api/v1/admin/two-step/setup").json()["secret"]
    assert c.post("/api/v1/admin/two-step/verify", json={"code": "000000"}).json()["code"] == "bad_totp"
    code = totp._code(secret, int(time.time() // 30))
    assert c.post("/api/v1/admin/two-step/verify", json={"code": code}).status_code == 204
    assert c.get("/api/v1/admin/features").status_code == 200
    # Same code can't be replayed; setup can't be redone once enabled
    assert c.post("/api/v1/admin/two-step/verify", json={"code": code}).json()["code"] == "bad_totp"
    assert c.post("/api/v1/admin/two-step/setup").json()["code"] == "totp_exists"
    # Secret is stored encrypted
    stored = sql("SELECT totp_secret_enc FROM users WHERE username = 'boss'")[0][0]
    assert secret.encode() not in bytes(stored)


def test_optional_two_step_password_unlock_and_code_confirmed_toggle(monkeypatch):
    monkeypatch.setattr(settings, "admin_require_two_step", False)
    c, _ = make_admin(monkeypatch)

    initial = c.get("/api/v1/admin/two-step").json()
    assert initial["enabled"] is False and initial["password_unlock"] is True
    assert c.get("/api/v1/admin/features").json()["code"] == "admin_two_step_required"
    assert c.post("/api/v1/admin/unlock/password", json={"password": "wrong"}).json()["code"] == "bad_password"
    assert c.post("/api/v1/admin/unlock/password", json={"password": PASSWORD}).status_code == 204
    assert c.get("/api/v1/admin/features").status_code == 200

    setup = c.post("/api/v1/admin/two-step/setup").json()
    assert setup["qr"].startswith("data:image/svg+xml;base64,")
    code = totp._code(setup["secret"], int(time.time() // 30))
    assert c.post("/api/v1/admin/two-step/verify", json={"code": code}).status_code == 204
    assert c.get("/api/v1/admin/two-step").json()["enabled"] is True
    assert c.post("/api/v1/admin/two-step/disable", json={"code": "000000"}).json()["code"] == "bad_totp"

    # TOTP replay protection requires a new time step after the setup confirmation.
    code = totp._code(setup["secret"], int(time.time() // 30) + 1)
    assert c.post("/api/v1/admin/two-step/disable", json={"code": code}).status_code == 204
    final = c.get("/api/v1/admin/two-step").json()
    assert final["enabled"] is False and final["password_unlock"] is True


def test_required_two_step_cannot_be_disabled(monkeypatch):
    monkeypatch.setattr(settings, "admin_require_two_step", True)
    c, _ = make_admin(monkeypatch)
    secret = two_step(c)
    code = totp._code(secret, int(time.time() // 30) + 1)
    response = c.post("/api/v1/admin/two-step/disable", json={"code": code})
    assert response.status_code == 403 and response.json()["code"] == "two_step_required"


def test_new_session_must_verify_again(monkeypatch):
    c, _ = make_admin(monkeypatch)
    two_step(c)
    c2 = make_client()
    assert c2.post("/api/v1/auth/login", json={"identifier": "boss", "password": PASSWORD}).status_code == 200
    assert c2.get("/api/v1/admin/users").json()["code"] == "admin_two_step_required"
    sql("UPDATE sessions SET admin_verified_at = now() - interval '13 hours'")
    assert c.get("/api/v1/admin/users").json()["code"] == "admin_two_step_required"


def test_totp_rfc6238_vector():
    # RFC 6238 test secret "12345678901234567890" (base32), T=59 -> 287082 (6 digits, SHA-1)
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # RFC 6238 public test vector, not a credential  gitleaks:allow
    assert totp.verify(secret, "287082", at=59) is not None
    assert totp.verify(secret, "287081", at=59) is None


def test_two_step_rate_limited(monkeypatch):
    c, _ = make_admin(monkeypatch)
    c.post("/api/v1/admin/two-step/setup")
    codes = [c.post("/api/v1/admin/two-step/verify", json={"code": "123456"}).status_code for _ in range(7)]
    assert 429 in codes


# ---------------------------------------------------------------- feature switches
def test_feature_switch_blocks_service_and_is_audited(monkeypatch):
    c, _ = make_admin(monkeypatch)
    two_step(c)
    u, _ = register("plain")
    assert u.get("/api/v1/platform/features").json()["weather"] is True

    r = c.put("/api/v1/admin/features/weather", json={"enabled": False})
    assert r.status_code == 200 and {f["key"]: f["enabled"] for f in r.json()}["weather"] is False
    assert u.get("/api/v1/platform/features").json()["weather"] is False
    blocked = u.get("/api/v1/weather/locations")
    assert blocked.status_code == 403 and blocked.json()["code"] == "feature_disabled"

    c.put("/api/v1/admin/features/messenger", json={"enabled": False})
    assert u.get("/api/v1/contacts").json()["code"] == "feature_disabled"
    assert u.get("/api/v1/calls/ice-servers").json()["code"] == "feature_disabled"
    assert u.get("/api/v1/auth/me").status_code == 200  # accounts keep working

    c.put("/api/v1/admin/features/weather", json={"enabled": True})
    assert u.get("/api/v1/weather/locations").status_code == 200
    assert c.put("/api/v1/admin/features/nope", json={"enabled": True}).status_code == 404
    entries = c.get("/api/v1/admin/audit").json()["entries"]
    assert [e["action"] for e in entries[:3]] == ["feature.on", "feature.off", "feature.off"]
    assert entries[0]["actor"] == "boss" and entries[0]["target_id"] == "weather"


def test_mcp_is_off_by_default(monkeypatch):
    u, _ = register("plain")
    assert u.get("/api/v1/platform/features").json()["mcp"] is False


# ---------------------------------------------------------------- users
def test_users_list_shows_usage_not_content(monkeypatch):
    c, _ = make_admin(monkeypatch)
    two_step(c)
    register("plain")
    data = c.get("/api/v1/admin/users", params={"q": "pla"}).json()
    assert data["total"] == 1
    row = data["users"][0]
    assert row["username"] == "plain" and row["sessions"] == 1 and row["messages_30d"] == 0
    assert not {"messages", "location", "locations", "contacts", "password_hash"} & set(row)


def test_suspend_signs_out_and_blocks_sign_in(monkeypatch):
    c, _ = make_admin(monkeypatch)
    two_step(c)
    u, plain = register("plain")
    assert c.post(f"/api/v1/admin/users/{plain['id']}/suspend", json={"reason": "spam"}).status_code == 204
    assert u.get("/api/v1/auth/me").status_code == 401
    r = make_client().post("/api/v1/auth/login", json={"identifier": "plain", "password": PASSWORD})
    assert r.status_code == 403 and r.json()["code"] == "account_suspended"
    assert c.post(f"/api/v1/admin/users/{plain['id']}/unsuspend").status_code == 204
    assert make_client().post("/api/v1/auth/login", json={"identifier": "plain", "password": PASSWORD}).status_code == 200


def test_admin_cannot_target_admins(monkeypatch):
    c, me = make_admin(monkeypatch)
    two_step(c)
    assert c.post(f"/api/v1/admin/users/{me['id']}/suspend", json={}).json()["code"] == "admin_target"


def test_audit_log_is_append_only_in_the_database(monkeypatch):
    make_admin(monkeypatch)
    with pytest.raises(Exception, match="append-only"):
        sql("UPDATE audit_log SET action = 'x'")
    with pytest.raises(Exception, match="append-only"):
        sql("DELETE FROM audit_log")


def test_admin_bootstrap_is_safe_with_many_workers(monkeypatch):
    """Several workers start at once on a fresh server: exactly one admin account, no errors."""
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(settings, "admin_email", "owner@example.com")
    monkeypatch.setattr(settings, "admin_password", "a very long admin password")

    def boot(_):
        with SessionLocal() as db:
            ensure_admin(db)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(boot, range(4)))  # raises if any worker failed
    with SessionLocal() as db:
        owners = list(db.scalars(select(User).where(User.email_is("owner@example.com"))))
    assert [u.role for u in owners] == ["admin"]
