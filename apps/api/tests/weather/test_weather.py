"""Weather module: auth, per-user isolation, caching/single-flight/stale, CSV safety, IMD, rate limits.

Outside providers are replaced by httpx.MockTransport; nothing here touches the internet.
"""

import asyncio
import csv
import io
import json

import httpx
import pytest

from app.core.cache import cache
from app.core.config import settings
from app.core.rate_limit import limiter
from app.modules.weather import http as weather_http
from app.modules.weather.models import MAX_LOCATIONS_PER_USER
from app.modules.weather.services import forecast as fc
from app.modules.weather.services import geocoding
from sqlalchemy import select

from app.core.database import SessionLocal
from app.modules.accounts.models.user import User
from app.modules.weather.models import WeatherLocation
from tests.conftest import make_client, register, sql

W = "/api/v1/weather"


def forecast_body(days: int = 7, date_value: str | None = None) -> dict:
    dates = [f"2026-11-{16 + i:02d}" for i in range(days)]
    if date_value is not None:
        dates[0] = date_value
    return {
        "latitude": 17.38, "longitude": 78.49, "timezone": "Asia/Kolkata",
        "current": {"time": "2026-11-16T12:00", "temperature_2m": 27.5},
        "hourly": {"time": [f"h{i}" for i in range(days * 24)],
                   "shortwave_radiation": [500.0] * (days * 24)},
        "daily": {"time": dates, "temperature_2m_max": [30.0] * days, "temperature_2m_min": [-5.5] * days,
                  "precipitation_sum": [1.0] * days, "wind_speed_10m_max": [10.0] * days,
                  "wind_gusts_10m_max": [20.0] * days, "shortwave_radiation_sum": [18.0] * days},
    }


class Upstream:
    """Programmable fake for every provider. `routes` maps a host to a handler(request) -> Response."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.routes: dict[str, object] = {}
        self.fail = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.fail:
            return httpx.Response(500, text="internal provider stack trace SECRET-DETAIL")
        handler = self.routes.get(request.url.host)
        if handler is None:
            return httpx.Response(404, json={"error": "no route"})
        return handler(request)

    def calls_to(self, host: str) -> list[httpx.Request]:
        return [c for c in self.calls if c.url.host == host]


@pytest.fixture
def upstream(monkeypatch):
    fake = Upstream()
    fake.routes["api.open-meteo.com"] = lambda r: httpx.Response(200, json=forecast_body())
    monkeypatch.setattr(weather_http, "_client", httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    monkeypatch.setattr(weather_http, "_slots", None)
    monkeypatch.setattr(geocoding, "_reverse_lock", None)
    monkeypatch.setattr(geocoding, "NOMINATIM_INTERVAL", 0.0)
    monkeypatch.setattr(settings, "imd_api_authorization_header", "")
    yield fake


@pytest.fixture
def alice(upstream):
    return register("alice", with_key=False)[0]


# ---------------------------------------------------------------- auth

@pytest.mark.parametrize("path", ["/current", "/forecast", "/locations", "/imd/feeds", "/iot/simulated",
                                  "/reports/export", "/locations/search?q=hyd"])
def test_requires_sign_in(upstream, path):
    r = make_client().get(W + path)
    assert r.status_code == 401
    assert upstream.calls == []


# ---------------------------------------------------------------- locations

def test_default_location_created_once(alice):
    r = alice.get(f"{W}/locations")
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 1 and rows[0]["is_default"] and rows[0]["name"] == settings.weather_default_location_name
    assert set(rows[0]) == {"id", "name", "latitude", "longitude", "is_default"}
    assert alice.get(f"{W}/locations").json() == rows
    assert sql("SELECT count(*) FROM weather_locations")[0][0] == 1


def test_one_default_invariant(alice):
    alice.get(f"{W}/locations")
    a = alice.post(f"{W}/locations", json={"name": "Pune", "latitude": 18.52, "longitude": 73.85,
                                             "is_default": True}).json()
    b = alice.post(f"{W}/locations", json={"name": "Goa", "latitude": 15.3, "longitude": 74.1}).json()
    rows = alice.get(f"{W}/locations").json()
    assert [r["id"] for r in rows if r["is_default"]] == [a["id"]]
    assert rows[0]["id"] == a["id"]

    r = alice.post(f"{W}/locations/{b['id']}/default")
    assert r.status_code == 200 and r.json()["is_default"]
    assert [r["id"] for r in alice.get(f"{W}/locations").json() if r["is_default"]] == [b["id"]]

    r = alice.put(f"{W}/locations/{a['id']}", json={"name": "Pune city", "latitude": 18.5, "longitude": 73.8,
                                                      "is_default": True})
    assert r.status_code == 200 and r.json()["name"] == "Pune city"
    assert [r["id"] for r in alice.get(f"{W}/locations").json() if r["is_default"]] == [a["id"]]

    # deleting the default promotes another place
    assert alice.delete(f"{W}/locations/{a['id']}").status_code == 204
    defaults = [r for r in alice.get(f"{W}/locations").json() if r["is_default"]]
    assert len(defaults) == 1
    assert sql("SELECT count(*) FROM weather_locations WHERE is_default")[0][0] == 1


def test_locations_are_private(alice):
    bob, _ = register("bob", with_key=False)
    loc = alice.post(f"{W}/locations", json={"name": "Home", "latitude": 1, "longitude": 2}).json()
    assert all(r["id"] != loc["id"] for r in bob.get(f"{W}/locations").json())
    body = {"name": "Mine now", "latitude": 0, "longitude": 0, "is_default": True}
    assert bob.put(f"{W}/locations/{loc['id']}", json=body).status_code == 404
    assert bob.post(f"{W}/locations/{loc['id']}/default").status_code == 404
    assert bob.delete(f"{W}/locations/{loc['id']}").status_code == 404
    with SessionLocal() as db:  # names are encrypted at rest
        row = db.get(WeatherLocation, loc["id"])
        assert (row.name, row.is_default) == ("Home", False)


def test_location_validation(alice):
    for bad in ({"name": "", "latitude": 0, "longitude": 0}, {"name": "x" * 121, "latitude": 0, "longitude": 0},
                {"name": "x", "latitude": 91, "longitude": 0}, {"name": "x", "latitude": 0, "longitude": -181}):
        assert alice.post(f"{W}/locations", json=bad).status_code == 422


def test_location_cap(alice):
    with SessionLocal() as db:  # encrypted columns: insert through the model
        uid = db.scalar(select(User.id).where(User.username == "alice"))
        db.add_all(WeatherLocation(user_id=uid, name=f"P{i}", latitude=0, longitude=0)
                   for i in range(1, MAX_LOCATIONS_PER_USER))
        db.commit()
    assert alice.post(f"{W}/locations", json={"name": "Last", "latitude": 0, "longitude": 0}).status_code == 201
    r = alice.post(f"{W}/locations", json={"name": "Too many", "latitude": 0, "longitude": 0})
    assert r.status_code == 409 and r.json()["code"] == "location_limit"
    assert sql("SELECT count(*) FROM weather_locations")[0][0] == MAX_LOCATIONS_PER_USER


# ---------------------------------------------------------------- forecast caching

def test_nearby_requests_share_one_upstream_call(alice, upstream):
    r1 = alice.get(f"{W}/forecast", params={"lat": 17.3612, "lon": 78.4762})
    r2 = alice.get(f"{W}/current", params={"lat": 17.3588, "lon": 78.4791})
    r3 = alice.get(f"{W}/solar/summary", params={"lat": 17.362, "lon": 78.483})
    r4 = alice.get(f"{W}/forecast", params={"lat": 17.36, "lon": 78.48, "days": 2})
    assert all(r.status_code == 200 for r in (r1, r2, r3, r4))
    calls = upstream.calls_to("api.open-meteo.com")
    assert len(calls) == 1
    assert calls[0].url.params["latitude"] == "17.36" and calls[0].url.params["longitude"] == "78.48"
    assert calls[0].url.params["forecast_days"] == "7"
    assert r1.json()["latitude"] == 17.3612 and len(r1.json()["data"]["daily"]["time"]) == 7
    assert len(r4.json()["data"]["daily"]["time"]) == 2 and len(r4.json()["data"]["hourly"]["time"]) == 48
    assert r2.json()["current"]["temperature_2m"] == 27.5 and r2.json()["timezone"] == "Asia/Kolkata"
    assert r3.json()["today"]["peak_sun_hours"] == 5.0


def test_concurrent_misses_single_flight(upstream):
    async def slow(_request):
        await asyncio.sleep(0.05)
        return httpx.Response(200, json=forecast_body())

    async def run():
        weather_http._client = httpx.AsyncClient(transport=httpx.MockTransport(slow))
        results = await asyncio.gather(*(fc.get_forecast(10.0 + i / 1000, 20.0, 3) for i in range(5)))
        return results

    try:
        results = asyncio.run(run())
    finally:
        weather_http._slots = None
    assert all(len(r["daily"]["time"]) == 3 for r in results)
    assert cache.upstream_calls == 1


def test_stale_data_served_when_provider_fails(alice, upstream, monkeypatch):
    assert alice.get(f"{W}/forecast").status_code == 200
    # expire the fresh window but keep the stale one (local tier; the shared Redis tier is bypassed)
    for entry in cache._local.values():
        entry.fresh_until = 0

    async def no_shared(_key):
        return None

    monkeypatch.setattr(cache, "_redis_get", no_shared)
    upstream.fail = True
    r = alice.get(f"{W}/forecast")
    assert r.status_code == 200
    assert r.json()["data"]["current"]["temperature_2m"] == 27.5
    assert len(upstream.calls_to("api.open-meteo.com")) == 2


def test_503_when_provider_fails_and_nothing_cached(alice, upstream):
    upstream.fail = True
    r = alice.get(f"{W}/forecast")
    assert r.status_code == 503
    assert r.json()["code"] == "weather_unavailable"
    assert "SECRET-DETAIL" not in r.text and "Traceback" not in r.text
    assert alice.get(f"{W}/reports/weekly").status_code == 503


def test_oversized_upstream_body_rejected(alice, upstream):
    big = b'{"daily": {}, "pad": "' + b"x" * (weather_http.MAX_RESPONSE_BYTES + 10) + b'"}'
    upstream.routes["api.open-meteo.com"] = lambda r: httpx.Response(200, content=big)
    assert alice.get(f"{W}/forecast").status_code == 503


def test_redirects_not_followed(alice, upstream):
    upstream.routes["api.open-meteo.com"] = lambda r: httpx.Response(
        302, headers={"Location": "http://169.254.169.254/latest"})
    assert alice.get(f"{W}/forecast").status_code == 503
    assert all(c.url.host == "api.open-meteo.com" for c in upstream.calls)


# ---------------------------------------------------------------- hazards

def test_hazards_degrade_to_unavailable_shapes(alice, upstream):
    r = alice.get(f"{W}/hazards", params={"radius_km": 500})
    assert r.status_code == 200
    body = r.json()
    assert body["earthquakes"]["status"] == "unavailable"  # USGS route not mocked -> 404
    assert "does not indicate safety" in body["earthquakes"]["message"]
    assert body["flood"]["status"] == "unavailable"
    assert body["weather_forecast"]["status"] == "available"
    assert body["official_weather_warnings"]["status"] == "credentials_required"
    assert alice.get(f"{W}/hazards", params={"radius_km": 0}).status_code == 422
    assert alice.get(f"{W}/hazards", params={"radius_km": 20001}).status_code == 422


def test_hazards_earthquakes_cached(alice, upstream):
    upstream.routes["earthquake.usgs.gov"] = lambda r: httpx.Response(200, json={"features": [
        {"id": "us1", "properties": {"mag": 4.1, "place": "Somewhere", "time": 1763251200000},
         "geometry": {"coordinates": [78.5, 17.4, 10]}}]})
    for _ in range(2):
        body = alice.get(f"{W}/hazards").json()
        assert body["earthquakes"]["status"] == "available"
        assert body["earthquakes"]["events"][0]["magnitude"] == 4.1
    assert len(upstream.calls_to("earthquake.usgs.gov")) == 1


# ---------------------------------------------------------------- reports / CSV

def test_csv_export_escapes_formulas(alice, upstream):
    upstream.routes["api.open-meteo.com"] = lambda r: httpx.Response(
        200, json=forecast_body(date_value='=HYPERLINK("http://evil","x")'))
    r = alice.get(f"{W}/reports/export", params={"days": 3})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"].startswith("attachment")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == 3
    assert rows[0]["date"] == "'=HYPERLINK(\"http://evil\",\"x\")"
    assert rows[1]["date"] == "2026-11-17"
    assert rows[0]["temperature_min_c"] == "-5.5"  # numbers are data, not formulas


def test_csv_safe_prefixes():
    for raw in ("=1+1", "+1", "-1", "@SUM(A1)", "\tx", "\rx"):
        assert fc.csv_safe(raw) == "'" + raw
    assert fc.csv_safe("Hyderabad") == "Hyderabad" and fc.csv_safe(-3.2) == -3.2


def test_monthly_report(alice):
    body = alice.get(f"{W}/reports/monthly").json()
    assert body["report_type"] == "monthly_estimate" and len(body["days"]) == 7
    assert alice.get(f"{W}/reports/daily").json()["days"][0]["date"] == "2026-11-16"


# ---------------------------------------------------------------- simulation settings

def test_simulation_config_is_per_user(alice):
    bob, _ = register("bob", with_key=False)
    cfg = {"panel_watts": 250, "battery_capacity_wh": 1000, "system_efficiency": 0.5, "daily_consumption_wh": 800}
    r = alice.post(f"{W}/iot/simulation/config", json=cfg)
    assert r.status_code == 200
    assert r.json() == {"status": "updated", "is_simulated": True, "config": {
        "panel_watts": 250, "battery_capacity_wh": 1000, "efficiency": 0.5, "daily_consumption_wh": 800}}
    assert alice.get(f"{W}/iot/simulation/config").json()["config"]["panel_watts"] == 250
    assert bob.get(f"{W}/iot/simulation/config").json()["config"]["panel_watts"] == 100

    sim = alice.get(f"{W}/iot/simulated").json()
    assert sim["is_simulated"] and sim["panel"]["rated_watts"] == 250
    assert sim["battery"]["capacity_wh"] == 1000 and sim["daily_consumption_wh"] == 800
    assert bob.get(f"{W}/iot/simulated").json()["panel"]["rated_watts"] == 100
    assert alice.get(f"{W}/iot/simulated", params={"panel_watts": 50}).json()["panel"]["rated_watts"] == 50

    cfg["system_efficiency"] = 1.5
    assert alice.post(f"{W}/iot/simulation/config", json=cfg).status_code == 422


# ---------------------------------------------------------------- IMD

def test_imd_allowlist_and_credentials(alice, upstream, monkeypatch):
    feeds = alice.get(f"{W}/imd/feeds").json()["feeds"]
    assert any(f["id"] == "city-forecast" and f["supported"] for f in feeds)
    assert alice.get(f"{W}/imd/feeds/not-a-feed").status_code == 404
    assert alice.get(f"{W}/imd/feeds/..%2F..%2Fadmin").status_code == 404

    r = alice.get(f"{W}/imd/feeds/city-forecast", params={"identifier": "42"})
    assert r.status_code == 200 and r.json()["status"] == "credentials_required"
    assert alice.get(f"{W}/alerts/cyclone").json()["status"] == "credentials_required"  # GDACS not mocked -> 404
    assert upstream.calls_to("api.imd.gov.in") == []

    secret = "Bearer top-secret-imd-token"
    monkeypatch.setattr(settings, "imd_api_authorization_header", secret)
    upstream.routes["api.imd.gov.in"] = lambda req: httpx.Response(200, json={"echo": dict(req.url.params)})
    r = alice.get(f"{W}/imd/feeds/city-forecast", params={"identifier": "42"})
    assert r.status_code == 200 and r.json()["status"] == "available"
    assert r.json()["data"] == {"echo": {"id": "42"}}
    assert upstream.calls[-1].headers["Authorization"] == secret
    assert upstream.calls[-1].url.path == "/api/v1/cityforecast"
    assert secret not in r.text

    upstream.routes["api.imd.gov.in"] = lambda req: httpx.Response(401, text=f"bad token {req.headers['Authorization']}")
    r = alice.get(f"{W}/imd/feeds/district-warning")
    assert r.json()["status"] == "unauthorized" and secret not in r.text
    r = alice.get(f"{W}/alerts/cyclone")
    assert r.json()["status"] == "credentials_required" and secret not in r.text


def test_cyclone_alert_geometry(alice, upstream, monkeypatch):
    monkeypatch.setattr(settings, "imd_api_authorization_header", "token")
    square = {"type": "Polygon", "coordinates": [[[78, 17], [79, 17], [79, 18], [78, 18], [78, 17]]]}

    def imd_routes(req):
        path = req.url.path
        if path.endswith("cyclone_track"):
            return httpx.Response(200, json={"data": {"observed": [{"lat": "17.5", "lon": "78.5"}], "forecast": []}})
        if path.endswith("cyclone_wind"):
            return httpx.Response(200, json={"data": {"34kt": square}})
        return httpx.Response(200, json={"data": None})

    upstream.routes["api.imd.gov.in"] = imd_routes
    body = alice.get(f"{W}/alerts/cyclone", params={"lat": 17.4, "lon": 78.5}).json()
    assert body["status"] == "active" and body["location_inside_wind_area"] == ["34kt"]
    assert body["nearest_track_point"]["distance_km"] == pytest.approx(11.1, abs=0.2)
    alice.get(f"{W}/alerts/cyclone", params={"lat": 10, "lon": 70})
    assert len(upstream.calls_to("api.imd.gov.in")) == 3  # raw feeds cached and shared across locations


# ---------------------------------------------------------------- geocoding

def test_search_normalizes_and_caches(alice, upstream):
    upstream.routes["geocoding-api.open-meteo.com"] = lambda r: httpx.Response(200, json={"results": [
        {"name": "Hyderabad", "latitude": 17.38, "longitude": 78.46, "country": "India", "extra": "x"}]})
    r1 = alice.get(f"{W}/locations/search", params={"q": "  Hyder\x00abad "})
    r2 = alice.get(f"{W}/locations/search", params={"q": "hyderabad"})
    assert r1.status_code == r2.status_code == 200
    assert r1.json()["query"] == "hyderabad" and r1.json()["source"] == "Open-Meteo Geocoding"
    assert r1.json()["results"][0]["name"] == "Hyderabad" and "extra" not in r1.json()["results"][0]
    calls = upstream.calls_to("geocoding-api.open-meteo.com")
    assert len(calls) == 1 and calls[0].url.params["name"] == "hyderabad"
    assert alice.get(f"{W}/locations/search", params={"q": "a"}).status_code == 422
    assert alice.get(f"{W}/locations/search", params={"q": "a" * 121}).status_code == 422
    assert alice.get(f"{W}/locations/search", params={"q": " \x01 b "}).status_code == 422


def test_reverse_geocode_cached_with_user_agent(alice, upstream):
    upstream.routes["nominatim.openstreetmap.org"] = lambda r: httpx.Response(200, json={
        "display_name": "Hyderabad, Telangana, India",
        "address": {"city": "Hyderabad", "state": "Telangana", "country": "India"}})
    r1 = alice.get(f"{W}/locations/reverse", params={"lat": 17.3912, "lon": 78.4867})
    r2 = alice.get(f"{W}/locations/reverse", params={"lat": 17.3888, "lon": 78.4871})
    assert r1.status_code == r2.status_code == 200
    assert r1.json() == {"name": "Hyderabad, Telangana, India", "display_name": "Hyderabad, Telangana, India",
                         "latitude": 17.3912, "longitude": 78.4867, "source": "OpenStreetMap Nominatim"}
    calls = upstream.calls_to("nominatim.openstreetmap.org")
    assert len(calls) == 1 and "ForYouPlatform" in calls[0].headers["User-Agent"]
    assert calls[0].url.params["lat"] == "17.39"
    upstream.fail = True
    assert alice.get(f"{W}/locations/reverse", params={"lat": 1, "lon": 1}).status_code == 503


# ---------------------------------------------------------------- rate limits

def test_weather_rate_limit(alice, monkeypatch):
    calls = []
    real_hit = limiter.hit

    def hit(key, limit, window_seconds):
        calls.append((key.split(":")[0], limit, window_seconds))
        return real_hit(key, limit, window_seconds)

    monkeypatch.setattr(limiter, "hit", hit)
    for _ in range(10):
        assert alice.get(f"{W}/locations/search", params={"q": "abc"}).status_code in (200, 503)
    assert ("wx", 120, 60) in calls and ("wx-search", 30, 60) in calls

    statuses = [alice.get(f"{W}/imd/feeds").status_code for _ in range(115)]
    assert statuses.count(200) == 110 and statuses[-1] == 429


def test_export_rate_limit(alice):
    statuses = [alice.get(f"{W}/reports/export").status_code for _ in range(11)]
    assert statuses[:10] == [200] * 10 and statuses[10] == 429


def test_responses_are_json_serialisable_for_shared_cache(alice):
    alice.get(f"{W}/forecast")
    for entry in cache._local.values():
        json.dumps(entry.value)


def test_default_location_auto_create_is_race_safe(alice):
    from concurrent.futures import ThreadPoolExecutor

    from app.core.database import SessionLocal
    from app.modules.weather.services import locations as loc_service

    user_id = sql("SELECT id FROM users WHERE username = 'alice'")[0][0]

    def first_visit(_):
        with SessionLocal() as db:
            return len(loc_service.list_locations(db, user_id))

    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(pool.map(first_visit, range(8)))
    assert counts == [1] * 8
    assert sql("SELECT count(*) FROM weather_locations")[0][0] == 1
