"""Our own TURN relay: short-lived credentials in coturn's TURN REST API format."""

import base64
import hashlib
import hmac
import uuid

import pytest

from app.core.config import Settings, settings
from app.modules.messenger.services import call_service
from tests.conftest import make_client, register

SECRET = "s" * 48


@pytest.fixture
def own_turn(monkeypatch):
    monkeypatch.setattr(settings, "turn_servers", "turn:turn.example.com:3478?transport=udp,turns:turn.example.com:5349?transport=tcp")
    monkeypatch.setattr(settings, "turn_shared_secret", SECRET)
    monkeypatch.setattr(settings, "turn_credential_ttl_seconds", 3600)


def test_credentials_match_coturn_scheme(own_turn):
    user = uuid.uuid4()
    username, credential, expires = call_service.turn_credentials(user, now=1_800_000_000)
    assert expires == 1_800_003_600
    exp, ref = username.split(":")
    assert exp == "1800003600" and len(ref) == 16 and str(user) not in username  # no raw user id in relay logs
    # coturn (use-auth-secret) checks exactly: base64(HMAC-SHA1(secret, username))
    assert credential == base64.b64encode(hmac.new(SECRET.encode(), username.encode(), hashlib.sha1).digest()).decode()
    # Stable per user, different between users
    assert call_service.turn_credentials(user, now=1_800_000_000)[0] == username
    assert call_service.turn_credentials(uuid.uuid4(), now=1_800_000_000)[0] != username


def test_signed_in_callers_get_our_relay(own_turn):
    c, _ = register("caller")
    servers = c.get("/api/v1/calls/ice-servers").json()["ice_servers"]
    ours = [s for s in servers if "username" in s]
    assert len(ours) == 1
    assert ours[0]["urls"] == ["turn:turn.example.com:3478?transport=udp", "turns:turn.example.com:5349?transport=tcp"]
    assert SECRET not in str(servers)  # the shared secret never leaves the server
    assert any("stun:" in u for s in servers for u in s["urls"])  # STUN still first choice (direct calls)


def test_anonymous_gets_nothing(own_turn):
    assert make_client().get("/api/v1/calls/ice-servers").status_code == 401


def test_no_relay_when_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "turn_servers", "")
    monkeypatch.setattr(settings, "turn_shared_secret", "")
    monkeypatch.setattr(settings, "turn_urls", "")
    monkeypatch.setattr(settings, "cloudflare_turn_key_id", "")
    c, _ = register("caller")
    assert all("username" not in s for s in c.get("/api/v1/calls/ice-servers").json()["ice_servers"])


def test_short_secret_rejected():
    with pytest.raises(ValueError, match="TURN_SHARED_SECRET"):
        Settings(turn_servers="turn:x:3478", turn_shared_secret="short")
