"""2C: our MCP server — OAuth 2.1 (DCR, PKCE, rotation), MCP JSON-RPC, scopes, admin switches, ring approval.

Outside weather providers are replaced by httpx.MockTransport (see test_weather); nothing touches the internet.
"""

import base64
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest

from app.core.config import settings
from app.core.database import SessionLocal
from app.modules.admin import features
from app.modules.mcp import oauth
from tests.conftest import make_client, register, sql
from tests.admin.test_admin import make_admin, two_step
from tests.devices.test_devices import quiet_push, report, setup_device, sign_in  # noqa: F401  (quiet_push: autouse)
from tests.weather.test_weather import upstream  # noqa: F401  (fixture)

REDIRECT = "https://assistant.example/callback"
ORIGIN = settings.public_origin.rstrip("/")


def mcp_on(enabled: bool = True) -> None:
    with SessionLocal() as db:
        features.set_enabled(db, "mcp", enabled, None)
        db.commit()
    features.invalidate()


@pytest.fixture(autouse=True)
def _mcp_enabled():
    mcp_on(True)


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def bare():
    """A client with no cookie and no CSRF header (like an outside assistant's backend)."""
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


def register_client(name: str = "Claude", uris: list[str] | None = None) -> str:
    r = bare().post("/oauth/register", json={"client_name": name, "redirect_uris": uris or [REDIRECT]})
    assert r.status_code == 201, r.text
    return r.json()["client_id"]


def auth_params(client_id: str, challenge: str, scope: str = "weather:read devices:read devices:location devices:ring",
                **extra) -> dict:
    return {"client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code", "scope": scope,
            "state": "xyz", "code_challenge": challenge, "code_challenge_method": "S256", **extra}


def get_code(user_client, client_id: str, scopes: list[str], challenge: str) -> str:
    params = auth_params(client_id, challenge)
    r = user_client.post("/api/v1/oauth/approve", json={**params, "approved_scopes": scopes})
    assert r.status_code == 200, r.text
    q = parse_qs(urlsplit(r.json()["redirect_to"]).query)
    assert q["state"] == ["xyz"] and q["iss"] == [ORIGIN]
    return q["code"][0]


def token_request(**form):
    return bare().post("/oauth/token", data=form)


def connect(user_client, scopes=("weather:read", "devices:read"), client_id: str | None = None) -> dict:
    client_id = client_id or register_client()
    verifier, challenge = pkce()
    code = get_code(user_client, client_id, list(scopes), challenge)
    r = token_request(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, client_id=client_id,
                      code_verifier=verifier)
    assert r.status_code == 200, r.text
    return {**r.json(), "client_id": client_id}


def rpc(token: str, method: str, params: dict | None = None, id_=1):
    body = {"jsonrpc": "2.0", "id": id_, "method": method, **({"params": params} if params is not None else {})}
    return bare().post("/mcp", json=body, headers={"Authorization": f"Bearer {token}"})


def call(token: str, tool: str, args: dict | None = None) -> dict:
    r = rpc(token, "tools/call", {"name": tool, "arguments": args or {}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def tool_names(token: str) -> set[str]:
    return {t["name"] for t in rpc(token, "tools/list").json()["result"]["tools"]}


def admin_console(monkeypatch):
    c, _ = make_admin(monkeypatch)
    two_step(c)
    return c


# ---------------------------------------------------------------- metadata
def test_metadata_endpoints():
    prm = bare().get("/.well-known/oauth-protected-resource").json()
    assert prm["resource"] == f"{ORIGIN}/mcp" and prm["authorization_servers"] == [ORIGIN]
    assert bare().get("/.well-known/oauth-protected-resource/mcp").json() == prm
    r = bare().get("/.well-known/oauth-authorization-server")
    assert r.headers["access-control-allow-origin"] == "*"
    asm = r.json()
    assert asm["issuer"] == ORIGIN
    assert asm["authorization_endpoint"] == f"{ORIGIN}/oauth/authorize"
    assert asm["token_endpoint"] == f"{ORIGIN}/oauth/token"
    assert asm["registration_endpoint"] == f"{ORIGIN}/oauth/register"
    assert asm["code_challenge_methods_supported"] == ["S256"]
    assert asm["token_endpoint_auth_methods_supported"] == ["none"]
    assert set(asm["grant_types_supported"]) == {"authorization_code", "refresh_token"}
    assert set(asm["scopes_supported"]) == {"weather:read", "devices:read", "devices:location", "devices:ring"}


# ---------------------------------------------------------------- registration
@pytest.mark.parametrize("uri", [
    "http://example.com/cb", "javascript:alert(1)", "https://x.example/cb#frag", "https://user:pw@x.example/cb",
    "myapp://cb", "http://localhost.evil.com/cb", "https:///nohost", "https://x.example/" + "a" * 600, "",
])
def test_registration_rejects_bad_redirect_uris(uri):
    r = bare().post("/oauth/register", json={"client_name": "x", "redirect_uris": [uri]})
    assert r.status_code == 400 and r.json()["error"] == "invalid_redirect_uri"


def test_registration_accepts_https_and_loopback_and_sanitizes_name():
    r = bare().post("/oauth/register", json={
        "client_name": "  Evil‮\u0000 App\n\tName " + "x" * 300,
        "redirect_uris": ["https://claude.ai/api/mcp/auth_callback", "http://localhost:6274/oauth/callback",
                          "http://127.0.0.1:33418/cb"]})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["token_endpoint_auth_method"] == "none" and "client_secret" not in body
    assert body["client_name"].startswith("Evil App Name x") and len(body["client_name"]) <= 100
    assert "‮" not in body["client_name"]


def test_registration_limits():
    assert bare().post("/oauth/register", json={"redirect_uris": [REDIRECT] * 6}).status_code == 400
    assert bare().post("/oauth/register", json={"redirect_uris": [REDIRECT],
                                                "token_endpoint_auth_method": "client_secret_basic"}).status_code == 400
    assert bare().post("/oauth/register", content=b"not json").status_code == 400
    for _ in range(8):  # 10 per hour per IP; the rejected attempts above count too
        bare().post("/oauth/register", json={"redirect_uris": [REDIRECT]})
    assert bare().post("/oauth/register", json={"redirect_uris": [REDIRECT]}).status_code == 429


# ---------------------------------------------------------------- consent + code + PKCE
def test_consent_info_requires_sign_in_and_valid_client():
    client_id = register_client("My Assistant")
    _, challenge = pkce()
    params = auth_params(client_id, challenge)
    assert make_client().get("/api/v1/oauth/authorize-info", params=params).status_code == 401
    alice, _ = register("alice", with_key=False)
    info = alice.get("/api/v1/oauth/authorize-info", params=params).json()
    assert info["client_name"] == "My Assistant" and info["redirect_host"] == "assistant.example"
    checked = {s["scope"]: s["checked"] for s in info["scopes"]}
    assert checked == {"weather:read": True, "devices:read": True, "devices:location": False, "devices:ring": False}
    # Wrong redirect, unknown client, no PKCE, plain PKCE
    assert alice.get("/api/v1/oauth/authorize-info", params={**params, "redirect_uri": REDIRECT + "x"}).status_code == 422
    assert alice.get("/api/v1/oauth/authorize-info", params={**params, "client_id": "nope"}).status_code == 422
    assert alice.get("/api/v1/oauth/authorize-info", params={**params, "code_challenge": ""}).status_code == 422
    assert alice.get("/api/v1/oauth/authorize-info", params={**params, "code_challenge_method": "plain"}).status_code == 422
    # Approve needs CSRF header like every other state-changing API call
    r = bare().post("/api/v1/oauth/approve", json={**params, "approved_scopes": ["weather:read"]},
                    cookies=alice.cookies)
    assert r.status_code == 403


def test_deny_redirects_with_access_denied():
    client_id = register_client()
    alice, _ = register("alice", with_key=False)
    _, challenge = pkce()
    r = alice.post("/api/v1/oauth/deny", json=auth_params(client_id, challenge))
    q = parse_qs(urlsplit(r.json()["redirect_to"]).query)
    assert r.json()["redirect_to"].startswith(REDIRECT + "?")
    assert q["error"] == ["access_denied"] and q["state"] == ["xyz"]


def test_approve_cannot_add_scopes_not_requested():
    client_id = register_client()
    alice, _ = register("alice", with_key=False)
    _, challenge = pkce()
    r = alice.post("/api/v1/oauth/approve", json={**auth_params(client_id, challenge, scope="weather:read"),
                                                  "approved_scopes": ["weather:read", "devices:ring"]})
    assert r.status_code == 422


def test_full_flow_and_code_checks():
    alice, _ = register("alice", with_key=False)
    client_id = register_client()
    verifier, challenge = pkce()

    # Wrong verifier fails (and consumes the code)
    code = get_code(alice, client_id, ["weather:read"], challenge)
    r = token_request(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, client_id=client_id,
                      code_verifier=pkce()[0])
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
    assert token_request(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, client_id=client_id,
                         code_verifier=verifier).json()["error"] == "invalid_grant"

    # Redirect mismatch fails
    code = get_code(alice, client_id, ["weather:read"], challenge)
    r = token_request(grant_type="authorization_code", code=code, redirect_uri=REDIRECT + "/other",
                      client_id=client_id, code_verifier=verifier)
    assert r.json()["error"] == "invalid_grant"

    # Missing verifier fails
    code = get_code(alice, client_id, ["weather:read"], challenge)
    assert token_request(grant_type="authorization_code", code=code, redirect_uri=REDIRECT,
                         client_id=client_id).json()["error"] == "invalid_grant"

    # Another client can't use the code
    other = register_client("Other")
    code = get_code(alice, client_id, ["weather:read"], challenge)
    assert token_request(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, client_id=other,
                         code_verifier=verifier).json()["error"] == "invalid_grant"

    # Happy path
    code = get_code(alice, client_id, ["weather:read", "devices:read"], challenge)
    r = token_request(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, client_id=client_id,
                      code_verifier=verifier)
    assert r.status_code == 200, r.text
    tokens = r.json()
    assert r.headers["cache-control"] == "no-store"
    assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == 3600
    assert tokens["scope"] == "weather:read devices:read"
    # Only digests are stored
    stored = [bytes(row[0]) for row in sql("SELECT token_hash FROM mcp_tokens")]
    assert hashlib.sha256(tokens["access_token"].encode()).digest() in stored
    assert all(tokens["access_token"].encode() not in s for s in stored)

    # Code reuse fails and revokes what it issued
    r = token_request(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, client_id=client_id,
                      code_verifier=verifier)
    assert r.json()["error"] == "invalid_grant"
    assert rpc(tokens["access_token"], "ping").status_code == 401


def test_expired_code_fails():
    alice, _ = register("alice", with_key=False)
    client_id = register_client()
    verifier, challenge = pkce()
    code = get_code(alice, client_id, ["weather:read"], challenge)
    sql("UPDATE mcp_auth_codes SET expires_at = now() - interval '1 second'")
    assert token_request(grant_type="authorization_code", code=code, redirect_uri=REDIRECT, client_id=client_id,
                         code_verifier=verifier).json()["error"] == "invalid_grant"


def test_token_endpoint_input_checks():
    assert bare().post("/oauth/token", json={"grant_type": "authorization_code"}).status_code == 400
    assert token_request(grant_type="password", username="a", password="b").json()["error"] == "unsupported_grant_type"


# ---------------------------------------------------------------- refresh
def test_refresh_rotation_and_reuse_detection():
    alice, _ = register("alice", with_key=False)
    t = connect(alice)
    r = token_request(grant_type="refresh_token", refresh_token=t["refresh_token"], client_id=t["client_id"])
    assert r.status_code == 200, r.text
    t2 = r.json()
    assert t2["refresh_token"] != t["refresh_token"] and t2["access_token"] != t["access_token"]
    assert rpc(t2["access_token"], "ping").status_code == 200
    # Wrong client can't refresh
    assert token_request(grant_type="refresh_token", refresh_token=t2["refresh_token"],
                         client_id="mcp_other").json()["error"] == "invalid_grant"
    # Reusing the old (rotated) refresh token revokes the whole grant
    r = token_request(grant_type="refresh_token", refresh_token=t["refresh_token"], client_id=t["client_id"])
    assert r.json()["error"] == "invalid_grant"
    assert rpc(t2["access_token"], "ping").status_code == 401
    assert token_request(grant_type="refresh_token", refresh_token=t2["refresh_token"],
                         client_id=t["client_id"]).json()["error"] == "invalid_grant"
    assert sql("SELECT count(*) FROM mcp_grants")[0][0] == 0
    assert "mcp.refresh_reuse" in [r[0] for r in sql("SELECT action FROM audit_log")]


def test_expired_access_token_rejected():
    alice, _ = register("alice", with_key=False)
    t = connect(alice)
    sql("UPDATE mcp_tokens SET expires_at = now() - interval '1 second' WHERE kind = 'access'")
    assert rpc(t["access_token"], "ping").status_code == 401


def test_revocation_endpoint():
    alice, _ = register("alice", with_key=False)
    t = connect(alice)
    assert bare().post("/oauth/revoke", data={"token": t["refresh_token"]}).status_code == 200
    assert rpc(t["access_token"], "ping").status_code == 401


# ---------------------------------------------------------------- /mcp protocol
def test_mcp_requires_bearer_with_resource_metadata_challenge():
    r = bare().post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert r.status_code == 401
    assert f'resource_metadata="{ORIGIN}/.well-known/oauth-protected-resource/mcp"' in r.headers["www-authenticate"]
    r = rpc("mcp_at_bogus", "ping")
    assert r.status_code == 401 and 'error="invalid_token"' in r.headers["www-authenticate"]
    # Cookies are never accepted on /mcp
    alice, _ = register("alice", with_key=False)
    assert alice.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    assert bare().get("/mcp").status_code == 405


def test_initialize_list_ping_and_errors():
    alice, _ = register("alice", with_key=False)
    t = connect(alice)["access_token"]
    init = rpc(t, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "test", "version": "1"}}).json()
    assert init["id"] == 1 and init["result"]["protocolVersion"] == "2025-06-18"
    assert "tools" in init["result"]["capabilities"] and init["result"]["serverInfo"]["name"]
    unknown = rpc(t, "initialize", {"protocolVersion": "1999-01-01"}).json()
    assert unknown["result"]["protocolVersion"] == "2025-11-25"
    # Notification → 202, no body
    r = bare().post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                    headers={"Authorization": f"Bearer {t}"})
    assert r.status_code == 202 and r.content == b""
    assert rpc(t, "ping").json()["result"] == {}
    assert rpc(t, "resources/list").json()["error"]["code"] == -32601
    assert rpc(t, "tools/call", {"name": "erase_device", "arguments": {}}).json()["error"]["code"] == -32602
    r = bare().post("/mcp", content=b"{bad", headers={"Authorization": f"Bearer {t}", "content-type": "application/json"})
    assert r.status_code == 400 and r.json()["error"]["code"] == -32700
    r = bare().post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                    headers={"Authorization": f"Bearer {t}", "MCP-Protocol-Version": "1999-01-01"})
    assert r.status_code == 400
    # Batch
    r = bare().post("/mcp", json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                  {"jsonrpc": "2.0", "method": "notifications/initialized"}],
                    headers={"Authorization": f"Bearer {t}"})
    assert [m["id"] for m in r.json()] == [1]

    tools = rpc(t, "tools/list").json()["result"]["tools"]
    names = {x["name"] for x in tools}
    assert names == {"weather_current", "weather_forecast", "solar_estimate", "cyclone_alerts", "hazards",
                     "devices_list"}
    assert all(x["inputSchema"]["type"] == "object" for x in tools)
    assert not names & {"lost_mode", "erase", "device_wipe", "messages", "contacts"}


def test_weather_tools_happy_path(upstream):  # noqa: F811
    alice, _ = register("alice", with_key=False)
    t = connect(alice)["access_token"]
    res = call(t, "weather_current", {"lat": 12.97, "lon": 77.59})
    assert res["isError"] is False
    data = json.loads(res["content"][0]["text"])
    assert data["current"]["temperature_2m"] == 27.5 and data["location"]["source"] == "given"

    # Default saved place when no coordinates
    data = json.loads(call(t, "weather_forecast", {"days": 2})["content"][0]["text"])
    assert data["location"]["name"] == settings.weather_default_location_name
    assert len(data["daily"]["time"]) == 2

    solar = json.loads(call(t, "solar_estimate", {"panel_watts": 500})["content"][0]["text"])
    assert solar["panel_watts"] == 500 and len(solar["daily"]) == 7 and "hourly" not in solar

    # Bad input → tool error, not a protocol error or HTTP 500
    bad = call(t, "weather_forecast", {"days": 30})
    assert bad["isError"] is True and "days" in bad["content"][0]["text"]
    assert call(t, "weather_current", {"lat": 10})["isError"] is True
    assert call(t, "weather_current", {"evil": 1})["isError"] is True

    # Provider down → isError, no HTTP 500
    upstream.fail = True
    from app.core.cache import cache
    cache.clear()
    down = call(t, "weather_current", {"lat": 1, "lon": 1})
    assert down["isError"] is True and "SECRET" not in down["content"][0]["text"]

    # Audit: one entry per call, never coordinates
    rows = sql("SELECT details::text FROM audit_log WHERE action = 'mcp.tool'")
    assert len(rows) >= 6
    assert all("12.97" not in r[0] and "77.59" not in r[0] for r in rows)
    assert json.loads(rows[0][0])["tool"] == "weather_current" and json.loads(rows[0][0])["client"] == "Claude"


def test_devices_tools_only_own_data_and_scopes():
    alice_laptop, _ = register("alice", with_key=False)
    phone = sign_in("alice")
    p = setup_device(phone, "Alice's phone")
    assert report(phone, lat=17.44, lon=78.35).status_code == 204
    bob, _ = register("bob", with_key=False)
    bob_phone = sign_in("bob")
    b = setup_device(bob_phone, "Bob's phone")

    t = connect(alice_laptop, scopes=("weather:read", "devices:read", "devices:location"))["access_token"]
    listed = json.loads(call(t, "devices_list")["content"][0]["text"])["devices"]
    assert [d["name"] for d in listed] == ["Alice's phone"]
    assert "17.44" not in json.dumps(listed) and "location" not in listed[0]

    # device_last_location is off by default (admin) → hidden and refused
    assert "device_last_location" not in tool_names(t)
    res = call(t, "device_last_location", {"device_id": p["device_id"]})
    assert res["isError"] is True

    sql("INSERT INTO mcp_tool_settings (tool, enabled) VALUES ('device_last_location', true)")
    assert "device_last_location" in tool_names(t)
    loc = json.loads(call(t, "device_last_location", {"device_id": p["device_id"]})["content"][0]["text"])
    assert loc["location"]["latitude"] == pytest.approx(17.44)
    # Bob's device: not found
    assert call(t, "device_last_location", {"device_id": b["device_id"]})["isError"] is True
    # Audit details never contain the coordinates or the device id
    for (details,) in sql("SELECT details::text FROM audit_log WHERE action = 'mcp.tool'"):
        assert "17.44" not in details and p["device_id"] not in details

    # A token without devices:location never sees it even when enabled by the admin
    t2 = connect(alice_laptop, scopes=("weather:read",), client_id=register_client("Other"))["access_token"]
    assert tool_names(t2) == {"weather_current", "weather_forecast", "solar_estimate", "cyclone_alerts", "hazards"}
    assert call(t2, "devices_list")["isError"] is True

    # Platform switch: devices module off hides device tools
    with SessionLocal() as db:
        features.set_enabled(db, "devices", False, None)
        db.commit()
    features.invalidate()
    assert not {"devices_list", "device_last_location"} & tool_names(t)


def test_ring_requires_in_app_confirmation(quiet_push):  # noqa: F811
    laptop, _ = register("alice", with_key=False)
    phone = sign_in("alice")
    p = setup_device(phone, "Alice's phone", fcm_token="f" * 40)
    t = connect(laptop, scopes=("devices:read", "devices:ring"))
    sql("INSERT INTO mcp_tool_settings (tool, enabled) VALUES ('device_ring', true)")
    assert "device_ring" in tool_names(t["access_token"])

    res = call(t["access_token"], "device_ring", {"device_id": p["device_id"], "seconds": 20})
    data = json.loads(res["content"][0]["text"])
    assert res["isError"] is False and data["status"] == "waiting_for_user_approval"
    assert "approve" in data["message"]
    # Nothing has rung yet
    assert sql("SELECT count(*) FROM device_commands")[0][0] == 0

    pending = laptop.get("/api/v1/oauth/connections").json()["ring_requests"]
    assert len(pending) == 1 and pending[0]["device_name"] == "Alice's phone" and pending[0]["client_name"] == "Claude"
    # Another user can't approve it
    bob, _ = register("bob", with_key=False)
    assert bob.post(f"/api/v1/oauth/ring-requests/{pending[0]['id']}/approve").status_code == 404

    assert laptop.post(f"/api/v1/oauth/ring-requests/{pending[0]['id']}/approve").status_code == 204
    rows = sql("SELECT kind, params::text, requested_from FROM device_commands")
    assert rows[0][0] == "ring" and '"seconds": 20' in rows[0][1] and "Claude" in rows[0][2]
    assert any(d[1].get("command") == "ring" for d in quiet_push["data"])
    # Single use
    assert laptop.post(f"/api/v1/oauth/ring-requests/{pending[0]['id']}/approve").status_code == 409
    assert laptop.get("/api/v1/oauth/connections").json()["ring_requests"] == []

    # Deny path
    call(t["access_token"], "device_ring", {"device_id": p["device_id"]})
    rid = laptop.get("/api/v1/oauth/connections").json()["ring_requests"][0]["id"]
    assert laptop.post(f"/api/v1/oauth/ring-requests/{rid}/deny").status_code == 204
    assert sql("SELECT count(*) FROM device_commands")[0][0] == 1

    # Admin switching the tool off blocks approval of anything still pending
    call(t["access_token"], "device_ring", {"device_id": p["device_id"]})
    rid = laptop.get("/api/v1/oauth/connections").json()["ring_requests"][0]["id"]
    sql("UPDATE mcp_tool_settings SET enabled = false WHERE tool = 'device_ring'")
    assert laptop.post(f"/api/v1/oauth/ring-requests/{rid}/approve").status_code == 409
    actions = [r[0] for r in sql("SELECT action FROM audit_log")]
    assert "mcp.ring_approved" in actions and "mcp.ring_denied" in actions


def test_ring_hidden_without_scope_or_admin_switch():
    laptop, _ = register("alice", with_key=False)
    t = connect(laptop, scopes=("devices:read", "devices:ring"))["access_token"]
    assert "device_ring" not in tool_names(t)  # admin default: off
    t2 = connect(laptop, scopes=("devices:read",), client_id=register_client("B"))["access_token"]
    sql("INSERT INTO mcp_tool_settings (tool, enabled) VALUES ('device_ring', true)")
    assert "device_ring" not in tool_names(t2)


def test_tool_call_rate_limit():
    laptop, _ = register("alice", with_key=False)
    t = connect(laptop)["access_token"]
    results = [call(t, "devices_list") for _ in range(31)]
    assert results[-1]["isError"] is True and "Rate limit" in results[-1]["content"][0]["text"]
    assert results[0]["isError"] is False


# ---------------------------------------------------------------- feature switch, revoke, admin
def test_mcp_feature_off_blocks_everything():
    alice, _ = register("alice", with_key=False)
    t = connect(alice)
    mcp_on(False)
    assert rpc(t["access_token"], "ping").status_code == 503
    assert bare().get("/.well-known/oauth-authorization-server").status_code == 503
    assert bare().get("/.well-known/oauth-protected-resource").status_code == 503
    assert bare().post("/oauth/register", json={"redirect_uris": [REDIRECT]}).status_code == 503
    r = token_request(grant_type="refresh_token", refresh_token=t["refresh_token"], client_id=t["client_id"])
    assert r.status_code == 503 and "turned off" in r.json()["error_description"]
    _, challenge = pkce()
    r = alice.get("/api/v1/oauth/authorize-info", params=auth_params(t["client_id"], challenge))
    assert r.status_code == 403 and r.json()["code"] == "feature_disabled"
    # Users can still see and revoke their connections
    conns = alice.get("/api/v1/oauth/connections").json()
    assert conns["enabled"] is False and len(conns["connections"]) == 1


def test_user_connections_and_revoke():
    alice, _ = register("alice", with_key=False)
    bob, _ = register("bob", with_key=False)
    t = connect(alice)
    assert rpc(t["access_token"], "ping").status_code == 200
    conns = alice.get("/api/v1/oauth/connections").json()["connections"]
    assert len(conns) == 1 and conns[0]["client_name"] == "Claude"
    assert [s["scope"] for s in conns[0]["scopes"]] == ["weather:read", "devices:read"]
    assert conns[0]["last_used_at"] is not None
    assert bob.get("/api/v1/oauth/connections").json()["connections"] == []
    assert bob.delete(f"/api/v1/oauth/connections/{conns[0]['id']}").status_code == 404
    assert alice.delete(f"/api/v1/oauth/connections/{conns[0]['id']}").status_code == 204
    assert rpc(t["access_token"], "ping").status_code == 401
    assert token_request(grant_type="refresh_token", refresh_token=t["refresh_token"],
                         client_id=t["client_id"]).json()["error"] == "invalid_grant"
    assert "mcp.revoked" in [r[0] for r in sql("SELECT action FROM audit_log")]


def test_suspended_user_tokens_stop_working(monkeypatch):
    alice, me = register("alice", with_key=False)
    t = connect(alice)
    sql(f"UPDATE users SET suspended_at = now() WHERE id = '{me['id']}'")
    assert rpc(t["access_token"], "ping").status_code == 401


def test_admin_tool_switches_and_clients(monkeypatch):
    alice, _ = register("alice", with_key=False)
    t = connect(alice)
    plain, _ = register("plain", with_key=False)
    assert plain.get("/api/v1/admin/mcp").status_code == 403
    admin = admin_console(monkeypatch)

    overview = admin.get("/api/v1/admin/mcp").json()
    defaults = {x["name"]: x["enabled"] for x in overview["tools"]}
    assert defaults == {"weather_current": True, "weather_forecast": True, "solar_estimate": True,
                        "cyclone_alerts": True, "hazards": True, "devices_list": True,
                        "device_last_location": False, "device_ring": False}
    assert overview["resource"] == f"{ORIGIN}/mcp"
    assert [(c["name"], c["users"]) for c in overview["clients"]] == [("Claude", 1)]

    r = admin.put("/api/v1/admin/mcp/tools/weather_current", json={"enabled": False})
    assert r.status_code == 200
    assert "weather_current" not in tool_names(t["access_token"])
    assert call(t["access_token"], "weather_current", {"lat": 1, "lon": 1})["isError"] is True
    assert admin.put("/api/v1/admin/mcp/tools/nope", json={"enabled": True}).status_code == 404

    r = admin.post(f"/api/v1/admin/mcp/clients/{t['client_id']}/revoke")
    assert r.json() == {"grants_revoked": 1}
    assert rpc(t["access_token"], "ping").status_code == 401
    actions = [r[0] for r in sql("SELECT action FROM audit_log")]
    assert "mcp.tool_off" in actions and "mcp.client_revoked" in actions and "mcp.approved" in actions


def test_resource_parameter_must_match():
    alice, _ = register("alice", with_key=False)
    client_id = register_client()
    _, challenge = pkce()
    params = auth_params(client_id, challenge, resource="https://other.example/mcp")
    assert alice.get("/api/v1/oauth/authorize-info", params=params).status_code == 422
    ok = auth_params(client_id, challenge, resource=oauth.resource_url())
    assert alice.get("/api/v1/oauth/authorize-info", params=ok).status_code == 200
