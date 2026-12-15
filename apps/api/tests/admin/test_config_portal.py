"""Integration settings managed in the admin portal: write-only secrets, validation, encryption, live effect."""

import pytest

from app.core import runtime_config as rc
from app.core.config import settings
from app.modules.notifications.services import email_service
from tests.admin.test_admin import make_admin, two_step
from tests.conftest import register, sql

URL = "/api/v1/admin/config"


@pytest.fixture
def admin(monkeypatch):
    c, _ = make_admin(monkeypatch)
    two_step(c)
    rc.invalidate()
    yield c
    rc.invalidate()


def field(sections, key):
    return next(f for s in sections for f in s["fields"] if f["key"] == key)


def test_only_verified_admin(monkeypatch):
    u, _ = register("plain")
    assert u.get(URL).json()["code"] == "not_admin"
    c, _ = make_admin(monkeypatch)
    assert c.get(URL).json()["code"] == "admin_two_step_required"


def test_secrets_are_write_only_and_encrypted(admin):
    secret = "xkeysib-" + "a1b2c3d4" * 8 + "WXYZ"
    r = admin.put(URL, json={"values": {"email.provider": "brevo", "email.brevo_api_key": secret,
                                        "email.from_email": "Sender@Example.com"}})
    assert r.status_code == 200, r.text
    f = field(r.json(), "email.brevo_api_key")
    assert f["value"] is None and f["has_value"] and f["preview"] == "••••WXYZ" and f["source"] == "portal"
    assert secret not in r.text and secret not in admin.get(URL).text
    assert field(r.json(), "email.from_email")["value"] == "sender@example.com"  # normalized
    raw = b"".join(bytes(v) for (v,) in sql("SELECT value FROM platform_config"))
    assert secret.encode() not in raw and b"sender@example.com" not in raw  # encrypted at rest
    assert rc.get("email.brevo_api_key") == secret and rc.email_delivery_enabled()


@pytest.mark.parametrize("values,fragment", [
    ({"email.from_email": "not-an-email"}, "valid email"),
    ({"email.smtp_port": "99999"}, "port"),
    ({"calls.turn_servers": "http://evil.example"}, "TURN address"),
    ({"calls.turn_shared_secret": "short"}, "at least 32"),
    ({"email.provider": "carrier-pigeon"}, "choose one"),
    ({"push.fcm_service_account_json": '{"type": "user"}'}, "service-account"),
    ({"nope.key": "x"}, "Unknown setting"),
])
def test_validation(admin, values, fragment):
    r = admin.put(URL, json={"values": values})
    assert r.status_code == 422 and fragment in r.json()["detail"]
    assert sql("SELECT count(*) FROM platform_config")[0][0] == 0  # nothing half-saved


def test_portal_overrides_env_and_clear_falls_back(admin, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "from-env.apps.googleusercontent.com")
    rc.invalidate()
    assert rc.source("signin.google_client_id") == "env"
    admin.put(URL, json={"values": {"signin.google_client_id": "from-portal.apps.googleusercontent.com"}})
    assert rc.get("signin.google_client_id").startswith("from-portal")
    assert admin.get("/api/v1/auth/config").json()["google"] is True
    admin.delete(f"{URL}/signin.google_client_id")
    assert rc.get("signin.google_client_id").startswith("from-env")


def test_generate_keys_takes_effect(admin, monkeypatch):
    monkeypatch.setattr(settings, "vapid_public_key", "")
    monkeypatch.setattr(settings, "vapid_private_key", "")
    rc.invalidate()
    r = admin.post(f"{URL}/generate/vapid")
    assert r.status_code == 200 and field(r.json(), "push.vapid_private_key")["value"] is None
    public = field(r.json(), "push.vapid_public_key")["value"]
    assert public and admin.get("/api/v1/auth/config").json()["push_public_key"] == public

    admin.post(f"{URL}/generate/turn-secret")
    admin.put(URL, json={"values": {"calls.turn_servers": "turn:relay.example.com:3478?transport=udp"}})
    servers = admin.get("/api/v1/calls/ice-servers").json()["ice_servers"]
    assert any(s.get("username") for s in servers)  # our relay offered with short-lived credentials


def test_test_email_reports_safely(admin, monkeypatch):
    admin.put(URL, json={"values": {"email.provider": "smtp", "email.smtp_host": "smtp.example.com",
                                    "email.from_email": "noreply@example.com"}})
    sent = []
    monkeypatch.setattr(email_service, "deliver", lambda to, *a: sent.append(to))
    r = admin.post(f"{URL}/test-email").json()
    assert r["ok"] is True and sent == ["boss@example.com"] and r["sent_to"] == "b***s@example.com"

    def boom(*a):
        import smtplib
        raise smtplib.SMTPAuthenticationError(535, b"5.7.8 internal detail")

    monkeypatch.setattr(email_service, "deliver", boom)
    r = admin.post(f"{URL}/test-email").json()
    assert r["ok"] is False and "App Password" in r["error"] and "5.7.8" not in r["error"]


def test_audit_records_names_not_values(admin):
    admin.put(URL, json={"values": {"email.smtp_password": "super secret password value"}})
    entries = admin.get("/api/v1/admin/audit").json()["entries"]
    e = next(x for x in entries if x["action"] == "config.changed")
    assert e["details"] == {"settings": ["email.smtp_password"]}
    assert "super secret" not in str(entries)
