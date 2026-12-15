"""Find My Device: registration, encrypted locations, remote commands, lost mode, remote erase."""

import secrets
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.config import settings
from app.main import app
from app.modules.notifications.services import fcm_service, push_service
from app.maintenance import cleanup_expired
from tests.conftest import PASSWORD, last_code, make_client, register, sql

ORIGIN = {"origin": settings.public_origin}


@pytest.fixture(autouse=True)
def quiet_push(monkeypatch):
    sent = {"notices": [], "data": []}
    monkeypatch.setattr(push_service, "notify", lambda user_id, payload, **kw: sent["notices"].append(payload))
    monkeypatch.setattr(push_service, "submit", lambda fn, *args: fn(*args))
    monkeypatch.setattr(fcm_service, "send_data", lambda token, data, **kw: sent["data"].append((token, data)) or True)
    return sent


def sign_in(username: str) -> TestClient:
    """A second signed-in device (new session) for an existing account."""
    c = make_client()
    r = c.post("/api/v1/auth/login", json={"identifier": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return c


def setup_device(c: TestClient, name: str, platform: str = "android", **extra) -> dict:
    body = {"install_id": extra.pop("install_id", secrets.token_urlsafe(24)), "name": name, "platform": platform,
            "model": "Pixel 9", "app_version": "1.0.0", **extra}
    r = c.put("/api/v1/devices/self", json=body)
    assert r.status_code == 200, r.text
    return {**r.json(), "install_id": body["install_id"]}


def now_iso(delta: timedelta = timedelta()) -> str:
    return (datetime.now(timezone.utc) + delta).isoformat()


def report(c: TestClient, lat: float = 17.4401, lon: float = 78.3489, **extra):
    return c.post("/api/v1/devices/self/location", json={
        "latitude": lat, "longitude": lon, "accuracy_m": 12.5, "source": "fused", "recorded_at": now_iso(), **extra})


def ws_headers(c: TestClient) -> dict:
    return {**ORIGIN, "cookie": f"{settings.cookie_name}={c.cookies.get(settings.cookie_name)}"}


# ---------------------------------------------------------------- registration & listing
def test_register_list_and_current_flag():
    laptop, _ = register("asha")
    phone = sign_in("asha")
    p = setup_device(phone, "Asha's phone", fcm_token="f" * 40)
    setup_device(laptop, "Laptop", platform="web")

    devices = {d["name"]: d for d in laptop.get("/api/v1/devices").json()}
    assert set(devices) == {"Asha's phone", "Laptop"}
    assert devices["Laptop"]["current"] is True and devices["Asha's phone"]["current"] is False
    assert devices["Asha's phone"]["can_wake"] is True and devices["Asha's phone"]["online"] is True
    assert devices["Asha's phone"]["id"] == p["device_id"]


def test_same_install_reuses_device_and_keeps_history():
    _, _ = register("ravi")
    phone = sign_in("ravi")
    first = setup_device(phone, "Phone")
    assert report(phone).status_code == 204
    phone.post("/api/v1/auth/logout")

    phone2 = sign_in("ravi")
    again = setup_device(phone2, "Phone", install_id=first["install_id"])
    assert again["device_id"] == first["device_id"]
    detail = phone2.get(f"/api/v1/devices/{first['device_id']}").json()
    assert len(detail["history"]) == 1 and detail["signed_in"] is True


def test_devices_are_private_to_their_owner():
    laptop, _ = register("meena")
    phone = sign_in("meena")
    dev = setup_device(phone, "Phone")
    report(phone)
    other, _ = register("intruder")
    assert other.get("/api/v1/devices").json() == []
    for method, path in [("get", ""), ("post", "/locate"), ("post", "/stop-ring"), ("patch", ""), ("delete", "")]:
        kwargs = {"json": {"name": "x"}} if method == "patch" else {}
        r = getattr(other, method)(f"/api/v1/devices/{dev['device_id']}{path}", **kwargs)
        assert r.status_code == 404, (method, path, r.text)
    r = other.post(f"/api/v1/devices/{dev['device_id']}/wipe", json={"password": PASSWORD, "confirm": "ERASE"})
    assert r.status_code == 404


def test_requires_sign_in():
    anon = make_client()
    assert anon.get("/api/v1/devices").status_code == 401
    assert anon.post("/api/v1/devices/self/location", json={}).status_code in (401, 422)


# ---------------------------------------------------------------- locations
def test_locations_are_encrypted_at_rest_and_decrypted_for_owner():
    laptop, _ = register("kiran")
    phone = sign_in("kiran")
    dev = setup_device(phone, "Phone")
    assert report(phone, lat=12.971599, lon=77.594566).status_code == 204

    rows = sql("SELECT ciphertext, nonce FROM device_locations")
    assert len(rows) == 1
    blob = bytes(rows[0][0])
    assert b"12.97" not in blob and b"77.59" not in blob and len(bytes(rows[0][1])) == 12

    loc = laptop.get("/api/v1/devices").json()[0]["location"]
    assert loc["latitude"] == pytest.approx(12.971599) and loc["longitude"] == pytest.approx(77.594566)
    assert loc["accuracy_m"] == 12.5 and loc["source"] == "fused"
    assert laptop.get(f"/api/v1/devices/{dev['device_id']}").json()["history"][0]["latitude"] == pytest.approx(12.971599)


def test_location_validation_and_history_trim(monkeypatch):
    _, _ = register("lata")
    phone = sign_in("lata")
    dev = setup_device(phone, "Phone")
    assert report(phone, lat=91).status_code == 422
    assert report(phone, recorded_at=now_iso(timedelta(hours=1))).status_code == 422
    assert report(phone, recorded_at=now_iso(-timedelta(days=30))).status_code == 422
    r = phone.post("/api/v1/devices/self/location", json={
        "latitude": 1, "longitude": 1, "accuracy_m": 5, "recorded_at": "2026-11-16T10:00:00"})
    assert r.status_code == 422  # naive time

    monkeypatch.setattr(settings, "device_location_history", 3)
    for i in range(6):
        assert report(phone, lat=10 + i).status_code == 204
    assert sql(f"SELECT count(*) FROM device_locations WHERE device_id = '{dev['device_id']}'")[0][0] == 3


def test_turning_find_off_forgets_locations_and_blocks_commands():
    laptop, _ = register("omkar")
    phone = sign_in("omkar")
    dev = setup_device(phone, "Phone")
    report(phone)
    r = phone.post("/api/v1/devices/self/find", json={"enabled": False})
    assert r.status_code == 200 and r.json()["find_enabled"] is False
    assert sql("SELECT count(*) FROM device_locations")[0][0] == 0
    assert report(phone).status_code == 403
    assert laptop.post(f"/api/v1/devices/{dev['device_id']}/locate").json()["code"] == "find_disabled"


# ---------------------------------------------------------------- commands
def test_locate_round_trip(quiet_push):
    laptop, _ = register("priya")
    phone = sign_in("priya")
    dev = setup_device(phone, "Phone", fcm_token="t" * 40)

    r = laptop.post(f"/api/v1/devices/{dev['device_id']}/locate")
    assert r.status_code == 202, r.text
    command_id = r.json()["id"]
    # The closed app is woken with a data-only push; the owner's devices get a security notice.
    assert quiet_push["data"][-1] == ("t" * 40, {"type": "fmd", "command": "locate", "command_id": command_id,
                                                  "device_id": dev["device_id"]})
    assert any(n["type"] == "device" and "located" in n["body"] for n in quiet_push["notices"])

    beat = phone.post("/api/v1/devices/self/heartbeat", json={"battery_pct": 41, "charging": False}).json()
    assert [c["kind"] for c in beat["commands"]] == ["locate"]
    assert phone.post("/api/v1/devices/self/heartbeat", json={}).json()["commands"] == []  # delivered once

    assert report(phone, command_id=command_id).status_code == 204
    detail = laptop.get(f"/api/v1/devices/{dev['device_id']}").json()
    assert detail["commands"][0]["status"] == "completed" and detail["battery_pct"] == 41
    assert detail["commands"][0]["requested_from"]


def test_cannot_command_current_or_signed_out_device():
    laptop, _ = register("dev")
    me = setup_device(laptop, "Laptop", platform="web")
    assert laptop.post(f"/api/v1/devices/{me['device_id']}/locate").json()["code"] == "current_device"

    phone = sign_in("dev")
    dev = setup_device(phone, "Phone")
    phone.post("/api/v1/auth/logout")
    r = laptop.post(f"/api/v1/devices/{dev['device_id']}/ring", json={"seconds": 30})
    assert r.status_code == 409 and r.json()["code"] == "device_signed_out"


def test_ring_bounds_and_stop_replaces_pending_ring():
    laptop, _ = register("sita")
    phone = sign_in("sita")
    dev = setup_device(phone, "Phone")
    assert laptop.post(f"/api/v1/devices/{dev['device_id']}/ring", json={"seconds": 600}).status_code == 422
    assert laptop.post(f"/api/v1/devices/{dev['device_id']}/ring", json={"seconds": 45}).status_code == 202
    assert laptop.post(f"/api/v1/devices/{dev['device_id']}/stop-ring").status_code == 202
    kinds = [c["kind"] for c in phone.post("/api/v1/devices/self/heartbeat", json={}).json()["commands"]]
    assert kinds == ["stop_ring"]


def test_ack_only_for_own_commands():
    laptop, _ = register("amit")
    phone = sign_in("amit")
    dev = setup_device(phone, "Phone")
    cmd = laptop.post(f"/api/v1/devices/{dev['device_id']}/ring", json={}).json()
    # The laptop isn't that device: it can't ack the phone's command.
    setup_device(laptop, "Laptop", platform="web")
    assert laptop.post(f"/api/v1/devices/self/commands/{cmd['id']}/ack", json={"status": "completed"}).status_code == 404
    assert phone.post(f"/api/v1/devices/self/commands/{cmd['id']}/ack",
                      json={"status": "failed", "detail": "Volume\nblocked"}).status_code == 204
    c = laptop.get(f"/api/v1/devices/{dev['device_id']}").json()["commands"][0]
    assert c["status"] == "failed" and c["detail"] == "Volume blocked"


def test_command_expiry_and_rate_limit(monkeypatch):
    laptop, _ = register("neha")
    phone = sign_in("neha")
    dev = setup_device(phone, "Phone")
    laptop.post(f"/api/v1/devices/{dev['device_id']}/locate")
    sql("UPDATE device_commands SET expires_at = now() - interval '1 minute'")
    cleanup_expired()
    assert sql("SELECT status FROM device_commands")[0][0] == "expired"
    assert phone.post("/api/v1/devices/self/heartbeat", json={}).json()["commands"] == []

    codes = [laptop.post(f"/api/v1/devices/{dev['device_id']}/locate").status_code for _ in range(25)]
    assert 429 in codes


# ---------------------------------------------------------------- lost mode
def test_lost_mode_and_unlock_on_device():
    laptop, _ = register("farah")
    phone = sign_in("farah")
    dev = setup_device(phone, "Phone")
    bad = laptop.post(f"/api/v1/devices/{dev['device_id']}/lost-mode",
                      json={"enabled": True, "message": "Lost", "contact": "<script>"})
    assert bad.status_code == 422
    r = laptop.post(f"/api/v1/devices/{dev['device_id']}/lost-mode",
                    json={"enabled": True, "message": "Please return‮ this phone", "contact": "+91 98765 43210"})
    assert r.status_code == 200 and r.json()["lost_mode"] is True

    state = phone.post("/api/v1/devices/self/heartbeat", json={}).json()
    assert state["lost_mode"] is True and state["lost_contact"] == "+91 98765 43210"
    assert "‮" not in state["lost_message"]

    assert phone.post("/api/v1/devices/self/unlock", json={"password": "wrong password!"}).status_code == 403
    ok = phone.post("/api/v1/devices/self/unlock", json={"password": PASSWORD})
    assert ok.status_code == 200 and ok.json()["lost_mode"] is False


# ---------------------------------------------------------------- remote erase
def test_wipe_requires_step_up_and_erases_on_next_contact(quiet_push):
    laptop, _ = register("zoya")
    phone = sign_in("zoya")
    dev = setup_device(phone, "Phone", fcm_token="z" * 40)
    report(phone)

    url = f"/api/v1/devices/{dev['device_id']}/wipe"
    assert laptop.post(url, json={"password": PASSWORD}).status_code == 422  # must type ERASE
    assert laptop.post(url, json={"password": "not my password", "confirm": "ERASE"}).json()["code"] == "bad_password"
    r = laptop.post(url, json={"password": PASSWORD, "confirm": "ERASE"})
    assert r.status_code == 200, r.text
    assert r.json()["signed_in"] is False and r.json()["wipe_requested_at"]
    assert quiet_push["data"][-1][1]["command"] == "wipe"
    assert sql("SELECT count(*) FROM device_locations")[0][0] == 0

    # The phone's session is gone; it's told to erase itself (and keeps being told).
    for _ in range(2):
        r = phone.get("/api/v1/auth/me")
        assert r.status_code == 401 and r.json()["code"] == "device_wiped"
    detail = laptop.get(f"/api/v1/devices/{dev['device_id']}").json()
    assert detail["wipe_completed_at"] and detail["commands"][0] == {**detail["commands"][0], "kind": "wipe",
                                                                     "status": "completed"}
    assert laptop.post(url, json={"password": PASSWORD, "confirm": "ERASE"}).status_code in (200, 409)


def test_wipe_with_email_code_and_not_current_device():
    laptop, _ = register("yash")
    me = setup_device(laptop, "Laptop", platform="web")
    r = laptop.post(f"/api/v1/devices/{me['device_id']}/wipe", json={"password": PASSWORD, "confirm": "ERASE"})
    assert r.json()["code"] == "current_device"

    phone = sign_in("yash")
    dev = setup_device(phone, "Phone")
    assert laptop.post("/api/v1/devices/wipe-code").status_code == 202
    r = laptop.post(f"/api/v1/devices/{dev['device_id']}/wipe",
                    json={"code": last_code("yash@example.com"), "confirm": "ERASE"})
    assert r.status_code == 200, r.text
    assert phone.get("/api/v1/devices").json()["code"] == "device_wiped"


def test_wipe_closes_the_devices_live_socket():
    laptop, _ = register("vik")
    phone = sign_in("vik")
    dev = setup_device(phone, "Phone")
    with TestClient(app) as tc:
        with tc.websocket_connect("/api/v1/ws", headers=ws_headers(phone)) as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}
            tc.post(f"/api/v1/devices/{dev['device_id']}/wipe", json={"password": PASSWORD, "confirm": "ERASE"},
                    headers={**ORIGIN, "X-Requested-With": "fetch", "cookie": ws_headers(laptop)["cookie"]})
            with pytest.raises(WebSocketDisconnect):
                for _ in range(5):
                    ws.receive_json()


def test_remove_device_signs_it_out():
    laptop, _ = register("isha")
    phone = sign_in("isha")
    dev = setup_device(phone, "Phone")
    assert laptop.delete(f"/api/v1/devices/{dev['device_id']}").status_code == 204
    r = phone.get("/api/v1/auth/me")
    assert r.status_code == 401 and r.json().get("code") != "device_wiped"
    assert laptop.get("/api/v1/devices").json() == []


def test_owner_socket_is_told_about_updates():
    laptop, _ = register("tara")
    phone = sign_in("tara")
    dev = setup_device(phone, "Phone")
    with TestClient(app) as tc:
        with tc.websocket_connect("/api/v1/ws", headers=ws_headers(laptop)) as ws:
            r = tc.post("/api/v1/devices/self/location", json={
                "latitude": 1.5, "longitude": 2.5, "accuracy_m": 9, "recorded_at": now_iso()},
                headers={**ORIGIN, "X-Requested-With": "fetch", "cookie": ws_headers(phone)["cookie"]})
            assert r.status_code == 204
            assert ws.receive_json() == {"type": "device_update", "device_id": dev["device_id"]}
