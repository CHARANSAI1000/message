"""Stolen / lost phone support cases: public form, owner code, cancel, admin verification, 24-hour window,
owner's live-location link, audit trail, no coordinates for the admin, rate limits."""

import re

import pytest

from app.core.database import SessionLocal
from app.modules.support import service as support_service
from app.modules.notifications.services import fcm_service, push_service
from sqlalchemy import select

from app.modules.support.models import SupportCase
from tests.conftest import OUTBOX, make_client, register, sql
from tests.admin.test_admin import make_admin, two_step
from tests.devices.test_devices import report, setup_device, sign_in

LAT, LON = 17.4401, 78.3489


@pytest.fixture(autouse=True)
def quiet_push(monkeypatch):
    monkeypatch.setattr(push_service, "notify", lambda user_id, payload, **kw: None)
    monkeypatch.setattr(push_service, "submit", lambda fn, *args: fn(*args))
    monkeypatch.setattr(fcm_service, "send_data", lambda token, data, **kw: True)


def case_body(identifier="asha", **over) -> dict:
    return {"identifier": identifier, "device_name": "Asha's phone", "last_used": "Yesterday evening, Hyderabad",
            "fir_number": "FIR 123/2026 Madhapur PS", "contact_email": "helper@example.org", **over}


def mails_to(addr: str) -> list[dict]:
    return [m for m in OUTBOX if m["to"] == addr]


def link_token(text: str, marker: str) -> str:
    return re.search(re.escape(marker) + r"([A-Za-z0-9_-]+)", text).group(1)


def code_from(addr: str) -> str:
    m = next(m for m in reversed(OUTBOX) if m["to"] == addr and "code" in m["subject"].lower())
    return re.search(r"\b(\d{6})\b", m["text"]).group(1)


@pytest.fixture
def owner():
    """Account 'asha' with a phone that reported a location."""
    register("asha")
    phone = sign_in("asha")
    dev = setup_device(phone, "Asha's phone", fcm_token="f" * 40)
    assert report(phone, LAT, LON, battery_pct=41).status_code == 204
    OUTBOX.clear()
    return {"phone": phone, "device_id": dev["device_id"]}


@pytest.fixture
def admin(monkeypatch):
    c, _ = make_admin(monkeypatch, "boss")
    two_step(c)
    return c


def open_case(c=None, **over) -> str:
    c = c or make_client()
    r = c.post("/api/v1/support/cases", json=case_body(**over))
    assert r.status_code == 202, r.text
    return r.json()["case_ref"]


def case_id(ref: str) -> str:
    return str(sql(f"SELECT id FROM support_cases WHERE ref = '{ref}'")[0][0])


def verified_case(admin, owner_fixture) -> tuple[str, str]:
    ref = open_case()
    pub = make_client()
    assert pub.post("/api/v1/support/cases/verify-code",
                    json={"case_ref": ref, "code": code_from("asha@example.com")}).status_code == 200
    cid = case_id(ref)
    base = f"/api/v1/support/admin/cases/{cid}"
    assert admin.put(f"{base}/checks", json={"check": "details", "ok": True}).status_code == 200
    assert admin.put(f"{base}/checks", json={"check": "fir", "ok": True}).status_code == 200
    r = admin.post(f"{base}/verify")
    assert r.status_code == 200, r.text
    return ref, cid


# ---------------------------------------------------------------- public form
def test_submit_same_response_for_unknown_account_and_emails(owner):
    c = make_client()
    known = c.post("/api/v1/support/cases", json=case_body())
    unknown = c.post("/api/v1/support/cases", json=case_body("nobody-here", contact_email="x@example.org"))
    assert known.status_code == unknown.status_code == 202
    assert set(known.json()) == set(unknown.json()) == {"case_ref"}

    account_mail = mails_to("asha@example.com")
    assert len(account_mail) == 2  # notice with cancel link + the code
    notice = next(m for m in account_mail if "support case was opened" in m["subject"])
    assert "/support#cancel=" in notice["text"] and "Not you?" in notice["html"]
    assert "h***r@example.org" in notice["text"]
    code_mail = next(m for m in account_mail if m is not notice)
    assert "cancel" in code_mail["text"].lower()
    # Contact gets the same confirmation either way
    assert len(mails_to("helper@example.org")) == 1 and len(mails_to("x@example.org")) == 1
    assert "sancharsaathi.gov.in" in mails_to("helper@example.org")[0]["text"]
    # Only the matched case is linked to the account, and the device name was matched
    with SessionLocal() as db:  # case details are encrypted at rest: read them through the model
        cases = {c.identifier: c for c in db.scalars(select(SupportCase))}
    assert {k: c.user_id is not None and c.device_id is not None for k, c in cases.items()} == {"asha": True, "nobody-here": False}
    # Tokens are stored hashed only
    token = link_token(notice["text"], "#cancel=")
    assert token.encode() not in cases["asha"].cancel_token_hash


def test_identifier_by_email_works(owner):
    open_case(identifier="ASHA@example.com")
    assert any("support case was opened" in m["subject"] for m in mails_to("asha@example.com"))


def test_code_verification(owner):
    ref = open_case()
    c = make_client()
    assert c.post("/api/v1/support/cases/verify-code", json={"case_ref": ref, "code": "000000"}).json()["code"] == "invalid_code"
    r = c.post("/api/v1/support/cases/verify-code", json={"case_ref": ref.replace("-", "").lower(),
                                                           "code": code_from("asha@example.com")})
    assert r.status_code == 200 and r.json()["email_code_ok"] is True
    assert sql(f"SELECT email_code_ok, status FROM support_cases WHERE ref='{ref}'")[0] == (True, "verifying")


def test_code_for_unknown_account_looks_like_a_wrong_code():
    ref = open_case(identifier="ghost")
    c = make_client()
    r = c.post("/api/v1/support/cases/verify-code", json={"case_ref": ref, "code": "123456"})
    assert r.status_code == 422 and r.json()["code"] == "invalid_code"
    assert c.post("/api/v1/support/cases/resend-code", json={"case_ref": ref}).status_code == 202
    assert c.post("/api/v1/support/cases/resend-code", json={"case_ref": "ZZZZ-ZZZZ"}).status_code == 202


def test_cancel_flow(owner, admin):
    ref = open_case()
    notice = next(m for m in mails_to("asha@example.com") if "opened" in m["subject"])
    token = link_token(notice["text"], "#cancel=")
    c = make_client()
    assert c.post("/api/v1/support/cases/cancel", json={"token": "x" * 43}).status_code == 404
    r = c.post("/api/v1/support/cases/cancel", json={"token": token})
    assert r.status_code == 200 and r.json() == {"case_ref": ref, "status": "cancelled"}
    # Can't be verified any more
    cid = case_id(ref)
    assert admin.put(f"/api/v1/support/admin/cases/{cid}/checks", json={"check": "fir", "ok": True}).json()["code"] == "case_locked"
    assert "support.case_cancelled" in [a for (a,) in sql("SELECT action FROM audit_log")]


# ---------------------------------------------------------------- admin
def test_admin_endpoints_need_admin_and_authenticator(owner, monkeypatch):
    ref = open_case()
    cid = case_id(ref)
    user, _ = register("plain")
    assert user.get("/api/v1/support/admin/cases").status_code == 403
    assert user.post(f"/api/v1/support/admin/cases/{cid}/verify").json()["code"] == "not_admin"
    boss, _ = make_admin(monkeypatch, "boss")
    r = boss.get("/api/v1/support/admin/cases")
    assert r.status_code == 403 and r.json()["code"] == "admin_two_step_required"
    assert make_client().get("/api/v1/support/admin/cases").status_code == 401


def test_cannot_verify_until_all_three_checks(owner, admin):
    ref = open_case()
    cid = case_id(ref)
    base = f"/api/v1/support/admin/cases/{cid}"
    assert admin.put(f"{base}/checks", json={"check": "details", "ok": True}).status_code == 200
    assert admin.put(f"{base}/checks", json={"check": "fir", "ok": True}).status_code == 200
    assert admin.post(f"{base}/verify").json()["code"] == "checks_incomplete"  # no email code yet
    # email_code can't be ticked by the admin
    assert admin.put(f"{base}/checks", json={"check": "email_code", "ok": True}).status_code == 422
    make_client().post("/api/v1/support/cases/verify-code", json={"case_ref": ref, "code": code_from("asha@example.com")})
    assert admin.put(f"{base}/checks", json={"check": "fir", "ok": False}).status_code == 200
    assert admin.post(f"{base}/verify").json()["code"] == "checks_incomplete"
    assert admin.put(f"{base}/checks", json={"check": "fir", "ok": True}).status_code == 200
    OUTBOX.clear()
    r = admin.post(f"{base}/verify")
    assert r.status_code == 200 and r.json()["status"] == "verified" and r.json()["window_open"] is True
    verified_mail = mails_to("asha@example.com")[0]
    assert "verified" in verified_mail["subject"] and "/support#cancel=" in verified_mail["text"]
    # Checks are locked once verified
    assert admin.put(f"{base}/checks", json={"check": "fir", "ok": False}).json()["code"] == "case_locked"


def test_unknown_account_case_cannot_be_verified(admin):
    cid = case_id(open_case(identifier="ghost"))
    r = admin.put(f"/api/v1/support/admin/cases/{cid}/checks", json={"check": "fir", "ok": True})
    assert r.json()["code"] == "no_account"
    detail = admin.get(f"/api/v1/support/admin/cases/{cid}").json()
    assert detail["account"] is None and detail["matched_account"] is False


def test_detail_compares_details_and_never_shows_coordinates(owner, admin):
    ref = open_case()
    cid = case_id(ref)
    listing = admin.get("/api/v1/support/admin/cases?status=open").json()
    assert [i["ref"] for i in listing["items"]] == [ref]
    assert admin.get("/api/v1/support/admin/cases?status=bogus").status_code == 422
    d = admin.get(f"/api/v1/support/admin/cases/{cid}").json()
    assert d["submitted"]["fir_number"] == "FIR 123/2026 Madhapur PS"
    assert d["account"]["username"] == "asha" and d["account"]["email_masked"] == "a***a@example.com"
    assert re.fullmatch(r"\d{4}-\d{2}", d["account"]["signed_up"])
    assert [x["name"] for x in d["account"]["devices"]] == ["Asha's phone"]
    assert d["device_id"] == owner["device_id"]
    for text in (str(d), str(listing)):
        assert "latitude" not in text and "17.44" not in text and "78.34" not in text


def test_actions_only_in_window_and_only_on_case_device(owner, admin):
    other_phone = sign_in("asha")
    other = setup_device(other_phone, "Spare phone")
    ref, cid = verified_case(admin, owner)
    base = f"/api/v1/support/admin/cases/{cid}"
    # Device can't be switched after verification
    assert admin.put(f"{base}/device", json={"device_id": other["device_id"]}).json()["code"] == "case_locked"

    OUTBOX.clear()
    r = admin.post(f"{base}/lost-mode", json={"enabled": True, "message": "Lost, please call", "contact": "+91 90000 00000"})
    assert r.status_code == 200, r.text
    assert sql(f"SELECT lost_mode FROM devices WHERE id = '{owner['device_id']}'")[0][0] is True
    assert sql(f"SELECT lost_mode FROM devices WHERE id = '{other['device_id']}'")[0][0] is False
    assert any("/support#cancel=" in m["text"] for m in mails_to("asha@example.com"))
    assert admin.post(f"{base}/ring", json={"seconds": 20}).status_code == 200
    kinds = sql(f"SELECT kind, requested_from FROM device_commands WHERE device_id = '{owner['device_id']}' ORDER BY created_at")
    assert [k for k, _ in kinds] == ["lost_mode", "ring"] and all(ref in f for _, f in kinds)
    assert sql(f"SELECT count(*) FROM device_commands WHERE device_id = '{other['device_id']}'")[0][0] == 0
    for r in (admin.post(f"{base}/lost-mode", json={"enabled": False}), admin.post(f"{base}/ring", json={})):
        assert "latitude" not in r.text and "17.44" not in r.text

    # Window over: everything refused
    sql(f"UPDATE support_cases SET verified_until = now() - interval '1 minute' WHERE id = '{cid}'")
    assert admin.post(f"{base}/ring", json={}).json()["code"] == "window_closed"
    assert admin.post(f"{base}/erase", json={"confirm": "ERASE"}).json()["code"] == "window_closed"
    assert admin.post(f"{base}/location-link").json()["code"] == "window_closed"


def test_actions_refused_before_verification(owner, admin):
    cid = case_id(open_case())
    assert admin.post(f"/api/v1/support/admin/cases/{cid}/ring", json={}).json()["code"] == "not_verified"


def test_erase_signs_device_out(owner, admin):
    _, cid = verified_case(admin, owner)
    base = f"/api/v1/support/admin/cases/{cid}"
    assert admin.post(f"{base}/erase", json={}).status_code == 422  # needs explicit confirm
    r = admin.post(f"{base}/erase", json={"confirm": "ERASE"})
    assert r.status_code == 200, r.text
    row = sql(f"SELECT session_id, wipe_requested_at IS NOT NULL FROM devices WHERE id = '{owner['device_id']}'")[0]
    assert row == (None, True)
    assert admin.post(f"{base}/erase", json={"confirm": "ERASE"}).json()["code"] == "wipe_pending"
    me = owner["phone"].get("/api/v1/auth/me")
    assert me.status_code == 401 and me.json()["code"] == "device_wiped"
    assert sql(f"SELECT count(*) FROM device_locations WHERE device_id = '{owner['device_id']}'")[0][0] == 0


def test_location_link_works_then_expires(owner, admin):
    ref, cid = verified_case(admin, owner)
    base = f"/api/v1/support/admin/cases/{cid}"
    OUTBOX.clear()
    r = admin.post(f"{base}/location-link")
    assert r.status_code == 200 and r.json()["location_link"]["active"] is True
    assert "17.44" not in r.text and "latitude" not in r.text
    contact_mail = mails_to("helper@example.org")[0]
    token = link_token(contact_mail["text"], "/support/location#t=")
    assert token not in r.text
    assert any("live-location link" in m["text"] for m in mails_to("asha@example.com"))

    c = make_client()
    loc = c.post("/api/v1/support/location", json={"token": token})
    assert loc.status_code == 200, loc.text
    body = loc.json()
    assert body["device_name"] == "Asha's phone" and body["battery_pct"] == 41
    assert body["location"]["latitude"] == LAT and len(body["trail"]) == 1
    assert set(body) == {"device_name", "battery_pct", "charging", "last_seen_at", "online", "lost_mode", "erased",
                         "location", "trail", "link_expires_at"}
    assert c.post("/api/v1/support/location", json={"token": "y" * 43}).json()["code"] == "link_expired"

    sql(f"UPDATE support_cases SET location_expires_at = now() - interval '1 second' WHERE id = '{cid}'")
    assert c.post("/api/v1/support/location", json={"token": token}).json()["code"] == "link_expired"


def test_closing_kills_location_link(owner, admin):
    _, cid = verified_case(admin, owner)
    base = f"/api/v1/support/admin/cases/{cid}"
    admin.post(f"{base}/location-link")
    token = link_token(mails_to("helper@example.org")[-1]["text"], "/support/location#t=")
    assert admin.post(f"{base}/close").json()["status"] == "closed"
    assert make_client().post("/api/v1/support/location", json={"token": token}).status_code == 404
    assert admin.post(f"{base}/close").json()["code"] == "case_finished"


def test_audit_entries_written(owner, admin):
    _, cid = verified_case(admin, owner)
    base = f"/api/v1/support/admin/cases/{cid}"
    admin.post(f"{base}/ring", json={})
    admin.post(f"{base}/location-link")
    admin.get(base)
    admin.post(f"{base}/close")
    actions = [a for (a,) in sql(f"SELECT action FROM audit_log WHERE target_id = '{cid}' ORDER BY id")]
    assert actions == ["support.case_opened", "support.email_code_ok", "support.check_details_ok", "support.check_fir_ok",
                       "support.case_verified", "support.ring", "support.location_link_sent", "support.case_viewed",
                       "support.case_closed"]
    history = admin.get(base).json()["history"]
    assert [h["action"] for h in history][-1] == "support.case_closed"


def test_cases_expire_after_seven_days(owner):
    ref = open_case()
    sql(f"UPDATE support_cases SET created_at = now() - interval '8 days' WHERE ref = '{ref}'")
    with SessionLocal() as db:
        support_service.delete_expired(db)
        db.commit()
    assert sql(f"SELECT status FROM support_cases WHERE ref = '{ref}'")[0][0] == "expired"
    sql(f"UPDATE support_cases SET created_at = now() - interval '31 days' WHERE ref = '{ref}'")
    with SessionLocal() as db:
        support_service.delete_expired(db)
        db.commit()
    assert sql("SELECT count(*) FROM support_cases")[0][0] == 0


def test_old_case_rejects_code_even_without_maintenance(owner):
    ref = open_case()
    code = code_from("asha@example.com")
    sql(f"UPDATE support_cases SET created_at = now() - interval '8 days' WHERE ref = '{ref}'")
    r = make_client().post("/api/v1/support/cases/verify-code", json={"case_ref": ref, "code": code})
    assert r.json()["code"] == "invalid_code"


# ---------------------------------------------------------------- rate limits
def test_rate_limit_per_identifier_same_for_unknown_accounts():
    for i in range(3):
        open_case(identifier="ghost", contact_email=f"c{i}@example.org", c=make_client())
    r = make_client().post("/api/v1/support/cases", json=case_body("ghost", contact_email="c9@example.org"))
    assert r.status_code == 429


def test_rate_limit_per_ip():
    c = make_client()
    for i in range(5):
        open_case(c=c, identifier=f"user{i}", contact_email=f"c{i}@example.org")
    assert c.post("/api/v1/support/cases", json=case_body("user9", contact_email="z@example.org")).status_code == 429


def test_code_guessing_is_limited(owner):
    ref = open_case()
    c = make_client()
    codes = [c.post("/api/v1/support/cases/verify-code", json={"case_ref": ref, "code": f"{i:06d}"}).status_code
             for i in range(12)]
    assert 429 in codes
