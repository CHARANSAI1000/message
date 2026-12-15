"""GDACS cyclone source: normalisation, region filter, caching, stale-on-error, IMD precedence, size caps.

Fixtures under tests/weather/fixtures/ are trimmed real GDACS responses (event list and MURASU-26 geometry).
GDACS is replaced by httpx.MockTransport (see `upstream` in test_weather); nothing touches the internet.
"""

import copy
import json
from pathlib import Path

import httpx
import pytest

from app.core.cache import cache
from app.core.config import settings
from app.modules.weather.services import gdacs
from tests.weather.test_weather import W, alice, upstream  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures"
EVENTS = json.loads((FIXTURES / "gdacs_tc_events.json").read_text())
MURASU = json.loads((FIXTURES / "gdacs_tc_geometry_murasu.json").read_text())
HOST = "www.gdacs.org"
MURASU_EVENT = {"from": "2026-11-01T00:00:00+00:00", "to": "2026-11-03T06:00:00+00:00"}


def events_with(current: set[int] = frozenset()) -> dict:
    data = copy.deepcopy(EVENTS)
    for feature in data["features"]:
        if feature["properties"]["eventid"] in current:
            feature["properties"]["iscurrent"] = "true"
    return data


def route(events: dict | None = None, geometry: dict | None = None):
    events = EVENTS if events is None else events

    def handler(request: httpx.Request) -> httpx.Response:
        if "geteventlist" in request.url.path:
            return httpx.Response(200, json=events)
        if request.url.path.endswith("getgeometry"):
            if request.url.params["eventid"] == "1001346":
                return httpx.Response(200, json=MURASU if geometry is None else geometry)
            return httpx.Response(200, json={"type": "FeatureCollection", "features": []})
        return httpx.Response(404)
    return handler


# ---------------------------------------------------------------- normalisation

def test_normalises_real_geometry():
    result = gdacs.normalize_geometry(MURASU, MURASU_EVENT)
    track = result["track"]
    assert len(track) == 12
    assert [p["forecast"] for p in track] == [False] * 10 + [True] * 2
    assert track[0] == {"lat": 11.6, "lon": 86.6, "time": "2026-11-01T00:00:00+00:00", "wind_kmph": None,
                        "category": "Tropical storm", "forecast": False}
    assert track[9]["time"] == "2026-11-03T06:00:00+00:00" and (track[9]["lat"], track[9]["lon"]) == (15.8, 80.2)
    assert track[9]["category"] == "Hurricane / typhoon strength"
    assert track[-1]["category"] == "Tropical depression" and track[-1]["time"] == "2026-11-04T06:00:00+00:00"
    # Only the cumulative impact areas, not the per-time WindRadii circles.
    assert [(z["level"], z["label"]) for z in result["wind_zones"]] == [
        ("green", "60 km/h"), ("orange", "90 km/h"), ("red", "120 km/h")]
    assert result["cone"]["type"] == "Polygon"
    for zone in result["wind_zones"]:
        ring = zone["geometry"]["coordinates"][0]
        assert ring[0] == ring[-1]
        assert all(round(v, 4) == v for point in ring for v in point)
    json.dumps(result)  # cacheable


def test_region_filter_and_event_fields():
    events = gdacs.regional_events(EVENTS)
    assert [e["gdacs_name"] for e in events] == ["MURASU-26", "ARNAB-26"]
    murasu = events[0]
    assert murasu["name"] == "Murasu" and murasu["alert_level"] == "red" and murasu["current"] is False
    assert murasu["max_wind_kmph"] == 157 and murasu["countries"] == ["India"]

    data = copy.deepcopy(EVENTS)
    props = data["features"][0]["properties"]  # XAVIER-26, Cook Islands: move it into the Bay of Bengal
    data["features"][0]["geometry"]["coordinates"] = [88.0, 14.0]
    props["iscurrent"] = "true"
    india_far = copy.deepcopy(data["features"][1])  # PENA-26 in the Pacific, but GDACS lists India
    india_far["properties"].update(eventid=1009999, country="Fiji, India")
    data["features"].append(india_far)
    names = [e["gdacs_name"] for e in gdacs.regional_events(data)]
    assert names[0] == "XAVIER-26"  # current storms first
    assert set(names) == {"XAVIER-26", "MURASU-26", "ARNAB-26", "PENA-26"}

    bad = {"features": [{"properties": {"eventid": "../x", "episodeid": 1, "country": "India"}},
                        {"properties": {"eventid": 5, "episodeid": None, "country": "India"}}, "junk", None]}
    assert gdacs.regional_events(bad) == []
    assert gdacs.regional_events({"features": {"not": "a list"}}) == []
    assert gdacs.regional_events([1, 2]) == []


def test_size_caps():
    big_ring = [[80 + i / 10000, 15 + (i % 7) / 1000] for i in range(20000)]
    geometry = {"type": "FeatureCollection", "features": (
        [{"type": "Feature", "properties": {"Class": "Poly_Red"},
          "geometry": {"type": "MultiPolygon", "coordinates": [[big_ring]] * 100}}] * 50
        + [{"type": "Feature", "properties": {"Class": f"Point_Polygon_Point_{i}", "key": "11010000"},
            "geometry": {"type": "Polygon", "coordinates": [[[80, 15], [80.1, 15], [80.1, 15.1], [80, 15]]]}}
           for i in range(1000)])}
    result = gdacs.normalize_geometry(geometry, MURASU_EVENT)
    assert len(result["track"]) == gdacs.MAX_TRACK_POINTS
    assert len(result["wind_zones"]) == gdacs.MAX_WIND_ZONES
    parts = result["wind_zones"][0]["geometry"]["coordinates"]
    assert len(parts) == gdacs.MAX_POLYGON_PARTS
    assert len(parts[0][0]) <= gdacs.MAX_RING_VERTICES + 1

    many = {"features": [{"properties": {"eventid": i, "episodeid": 1, "country": "India", "eventname": "X" * 500},
                          "geometry": {"type": "Point", "coordinates": [80, 15]}} for i in range(1, 2000)]}
    events = gdacs.regional_events(many)
    assert len(events) == gdacs.MAX_STORMS and len(events[0]["gdacs_name"]) <= 60


# ---------------------------------------------------------------- endpoint: IMD not configured

def test_fallback_without_imd_no_current_storm(alice, upstream):
    upstream.routes[HOST] = route()
    r = alice.get(f"{W}/alerts/cyclone", params={"lat": 17.385, "lon": 78.486})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "no_active_system_reported" and body["primary"] == "gdacs"
    assert "GDACS" in body["source"] and "not a guarantee" in body["message"]
    assert body["track"] == {"observed": [], "forecast": []} and body["alerts"] == []
    assert body["imd"]["status"] == "credentials_required"
    assert [s["name"] for s in body["storms"]] == ["Murasu", "Arnab"]
    murasu = body["storms"][0]
    assert murasu["current"] is False and murasu["affected_location"] is False
    assert murasu["latest"]["time"] == "2026-11-03T06:00:00+00:00"
    assert murasu["distance_km"] == pytest.approx(254, abs=5)  # Hyderabad -> 15.8 N 80.2 E
    assert len(murasu["track"]) == 12 and len(murasu["wind_zones"]) == 3
    assert body["storms"][1]["track"][0]["lat"] == 16.4  # no geometry features: falls back to the list point
    assert upstream.calls_to("api.imd.gov.in") == []
    list_call = next(c for c in upstream.calls_to(HOST) if "geteventlist" in c.url.path)
    assert list_call.url.params["eventlist"] == "TC"


def test_fallback_active_storm_inside_red_zone(alice, upstream):
    upstream.routes[HOST] = route(events_with({1001346}))
    body = alice.get(f"{W}/alerts/cyclone", params={"lat": 15.8, "lon": 80.2}).json()
    assert body["status"] == "active"
    assert len(body["track"]["observed"]) == 10 and len(body["track"]["forecast"]) == 2
    assert body["track"]["observed"][0]["cyclone_name"] == "Murasu"
    assert body["nearest_track_point"]["distance_km"] == 0
    murasu = body["storms"][0]
    assert murasu["inside_zones"] == ["green", "orange", "red"] and murasu["affected_location"] is True
    assert {a["level"] for a in body["alerts"]} == {"orange", "red"}
    assert "Murasu red" in body["location_inside_wind_area"]
    assert len(body["wind_zones"]) == 3

    far = alice.get(f"{W}/alerts/cyclone", params={"lat": 28.6, "lon": 77.2}).json()
    assert far["storms"][0]["affected_location"] is False and far["alerts"] == []


def test_gdacs_cached_and_shared_across_locations(alice, upstream):
    upstream.routes[HOST] = route()
    alice.get(f"{W}/alerts/cyclone", params={"lat": 17.4, "lon": 78.5})
    first = len(upstream.calls_to(HOST))
    assert first == 3  # list + two geometries
    alice.get(f"{W}/alerts/cyclone", params={"lat": 10, "lon": 70})
    assert len(upstream.calls_to(HOST)) == first
    for entry in cache._local.values():
        json.dumps(entry.value)


def test_gdacs_stale_on_error(alice, upstream, monkeypatch):
    upstream.routes[HOST] = route()
    assert alice.get(f"{W}/alerts/cyclone").json()["status"] == "no_active_system_reported"
    for entry in cache._local.values():
        entry.fresh_until = 0

    async def no_shared(_key):
        return None

    monkeypatch.setattr(cache, "_redis_get", no_shared)
    upstream.fail = True
    r = alice.get(f"{W}/alerts/cyclone")
    assert r.status_code == 200
    assert [s["name"] for s in r.json()["storms"]] == ["Murasu", "Arnab"]
    assert r.json()["storms"][0]["geometry_status"] == "available"


def test_gdacs_down_and_imd_not_configured(alice, upstream):
    upstream.fail = True
    r = alice.get(f"{W}/alerts/cyclone")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "credentials_required" and body["storms"] == []
    assert body["gdacs"]["status"] == "unavailable" and "does not mean" in body["gdacs"]["message"]
    assert "SECRET-DETAIL" not in r.text


def test_empty_gdacs_answer_is_no_active_system(alice, upstream):
    upstream.routes[HOST] = lambda request: httpx.Response(204)
    body = alice.get(f"{W}/alerts/cyclone").json()
    assert body["status"] == "no_active_system_reported" and body["storms"] == []


def test_geometry_failure_keeps_storm_with_list_position(alice, upstream):
    def handler(request):
        if "geteventlist" in request.url.path:
            return httpx.Response(200, json=events_with({1001346}))
        return httpx.Response(500, text="SECRET-DETAIL")
    upstream.routes[HOST] = handler
    r = alice.get(f"{W}/alerts/cyclone")
    body = r.json()
    assert body["status"] == "active" and "SECRET-DETAIL" not in r.text
    murasu = body["storms"][0]
    assert murasu["geometry_status"] == "unavailable" and murasu["wind_zones"] == []
    assert murasu["track"] == [{"lat": 15.8, "lon": 80.2, "time": "2026-11-03T06:00:00+00:00",
                                "wind_kmph": None, "category": None, "forecast": False}]


# ---------------------------------------------------------------- endpoint: IMD configured

def test_imd_primary_when_configured(alice, upstream, monkeypatch):
    monkeypatch.setattr(settings, "imd_api_authorization_header", "token")
    upstream.routes[HOST] = route(events_with({1001346}))
    upstream.routes["api.imd.gov.in"] = lambda req: httpx.Response(200, json={"data": (
        {"observed": [], "forecast": []} if req.url.path.endswith("cyclone_track") else None)})
    body = alice.get(f"{W}/alerts/cyclone").json()
    # IMD answered but has no position while GDACS has a current storm: GDACS leads so the map shows it.
    assert body["primary"] == "gdacs" and body["status"] == "active"
    assert body["storms"][0]["current"] is True

    # IMD has no track and GDACS has no current storm either: IMD's own answer is kept as primary.
    cache.clear()
    upstream.routes[HOST] = route(events_with(set()))
    body = alice.get(f"{W}/alerts/cyclone").json()
    assert body["primary"] == "imd" and body["source"].startswith("India Meteorological Department")
    assert body["status"] == "no_active_system_reported"
    assert body["gdacs"]["status"] == "available"

    upstream.routes[HOST] = route(events_with({1001346}))

    # IMD rejects the credential: GDACS takes over
    cache.clear()
    upstream.routes["api.imd.gov.in"] = lambda req: httpx.Response(401, text="bad token")
    body = alice.get(f"{W}/alerts/cyclone").json()
    assert body["primary"] == "gdacs" and body["status"] == "active"
    assert body["imd"]["status"] == "credentials_required" and "token" not in json.dumps(body["imd"])
