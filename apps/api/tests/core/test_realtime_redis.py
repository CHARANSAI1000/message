"""Scale-out real-time (Redis pub/sub between instances). Runs only with `make test-redis`."""

import json
import os
import time

import pytest
import redis
from fastapi.testclient import TestClient

from app.core import realtime
from app.core.config import settings
from app.main import app
from tests.conftest import register

pytestmark = pytest.mark.skipif(not os.environ.get("REDIS_URL"), reason="needs Redis (make test-redis)")


def ws_headers(c) -> dict:
    return {"origin": settings.public_origin, "cookie": f"{settings.cookie_name}={c.cookies.get(settings.cookie_name)}"}


def test_event_from_another_instance_arrives_after_a_quiet_period():
    """Regression: the subscriber used a 2 s read timeout and silently resubscribed when the channel was
    quiet, losing events published in that gap. It must stay subscribed through silence."""
    c, me = register("quiet")
    publisher = redis.Redis.from_url(os.environ["REDIS_URL"])
    with TestClient(app) as tc:
        with tc.websocket_connect("/api/v1/ws", headers=ws_headers(c)) as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}
            deadline = time.time() + 5
            while publisher.pubsub_numsub(realtime.CHANNEL)[0][1] < 1 and time.time() < deadline:
                time.sleep(0.05)
            time.sleep(3.5)  # longer than the old socket timeout: nothing happens on the channel
            event = {"type": "sync"}
            delivered = publisher.publish(realtime.CHANNEL, json.dumps(
                {"o": "another-instance", "k": "deliver", "u": [me["id"]], "e": event}))
            assert delivered >= 1  # someone is still subscribed
            assert ws.receive_json() == event


def test_subscriber_does_not_churn():
    """The subscription is long-lived: the number of subscribers stays steady (no reconnect loop)."""
    publisher = redis.Redis.from_url(os.environ["REDIS_URL"])
    with TestClient(app):
        deadline = time.time() + 5
        while publisher.pubsub_numsub(realtime.CHANNEL)[0][1] < 1 and time.time() < deadline:
            time.sleep(0.05)
        samples = []
        for _ in range(8):
            samples.append(publisher.pubsub_numsub(realtime.CHANNEL)[0][1])
            time.sleep(0.5)
        assert min(samples) >= 1, samples
