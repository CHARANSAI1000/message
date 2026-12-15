"""Tropical cyclones from GDACS (Global Disaster Alert and Coordination System, EC JRC / UN OCHA).

Free and keyless. Only the backend talks to GDACS (through `http.get_json`, cached); the browser gets a
compact, size-capped, already-normalised payload it can draw on our own map.

- Event list (TC, last LOOKBACK_DAYS): kept when the event's position is in the Indian region / North
  Indian Ocean box, or GDACS lists India as an affected country.
- Per event geometry: track points (`Point_Polygon_Point_N` circles, time from their `key` MMDDHHMM),
  track segments (`Line_Line_N`, which carry the category code and the `forecast` flag), cumulative
  wind-impact areas (`Poly_Green/Orange/Red` without a `featuretype`) and the uncertainty cone (`Poly_Cones`).

Cached values are shared by everyone; per-location values (distance, "inside a zone") are computed per request.
"""

import asyncio
import math
import re
from datetime import datetime, timedelta, timezone

from app.core.cache import cache
from app.core.config import settings
from app.core import runtime_config as rc
from app.modules.weather import http
from app.modules.weather.http import UpstreamError
from app.modules.weather.services import imd
from app.modules.weather.services.imd import distance_km, geometry_contains

SOURCE = "GDACS (EC JRC / UN OCHA)"
EVENTS_URL = "https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH"
GEOMETRY_URL = "https://www.gdacs.org/gdacsapi/api/polygons/getgeometry"

LIST_TTL, LIST_STALE = 600, 6 * 3600          # 10 min fresh, 6 h stale-on-error
GEOMETRY_TTL, GEOMETRY_STALE = 900, 24 * 3600  # 15 min fresh, 24 h stale-on-error
LOOKBACK_DAYS = 14

# Indian region / North Indian Ocean: lat -5..35, lon 40..100.
REGION = {"lat_min": -5.0, "lat_max": 35.0, "lon_min": 40.0, "lon_max": 100.0}

# Size caps: a bad upstream payload can't blow up our cache or responses.
MAX_EVENTS_SCANNED = 300
MAX_STORMS = 8
MAX_TRACK_POINTS = 120
MAX_LINES = 200
MAX_WIND_ZONES = 12
MAX_POLYGON_PARTS = 20
MAX_RINGS_PER_POLYGON = 5
MAX_RING_VERTICES = 600
MAX_TEXT = 120

LEVELS = ("green", "orange", "red")
CATEGORY_LABELS = {
    "TD": "Tropical depression", "TS": "Tropical storm", "HU": "Hurricane / typhoon strength",
    "TY": "Hurricane / typhoon strength", "STY": "Super typhoon", "SS": "Subtropical storm",
    "SD": "Subtropical depression", "EX": "Extratropical", "LO": "Low",
}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


# ---------------------------------------------------------------- small parsers

def _text(value, limit: int = MAX_TEXT) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    text = _CONTROL.sub("", str(value)).strip()
    return text[:limit] or None


def _int(value) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number < 10**10 else None


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _lonlat(point) -> tuple[float, float] | None:
    if not isinstance(point, (list, tuple)) or len(point) < 2:
        return None
    lon, lat = _num(point[0]), _num(point[1])
    if lon is None or lat is None or not (-180 <= lon <= 180 and -90 <= lat <= 90):
        return None
    return round(lon, 4) + 0.0, round(lat, 4) + 0.0


def _utc(value) -> datetime | None:
    """GDACS times are UTC without an offset."""
    text = _text(value, 40)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _truthy(value) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _level(value) -> str | None:
    text = (_text(value, 20) or "").lower()
    return text if text in LEVELS else None


def display_name(event_name: str | None) -> str:
    """'MURASU-26' -> 'Murasu' (GDACS appends the season's two-digit year)."""
    name = re.sub(r"-\d{2}$", "", event_name or "").strip()
    if not name:
        return "Unnamed system"
    return name.title() if name.isupper() and any(c.isalpha() for c in name) else name


# ---------------------------------------------------------------- geometry

def _ring(raw) -> list | None:
    if not isinstance(raw, list):
        return None
    points = [p for p in (_lonlat(v) for v in raw[:MAX_RING_VERTICES * 50]) if p is not None]
    if len(points) < 3:
        return None
    if len(points) > MAX_RING_VERTICES:
        step = math.ceil(len(points) / MAX_RING_VERTICES)
        points = points[::step]
    ring = [list(p) for p in points]
    if ring[0] != ring[-1]:
        ring.append(list(ring[0]))
    return ring if len(ring) >= 4 else None


def _polygon(raw) -> list | None:
    if not isinstance(raw, list) or not raw:
        return None
    outer = _ring(raw[0])
    if outer is None:
        return None
    holes = [r for r in (_ring(h) for h in raw[1:MAX_RINGS_PER_POLYGON]) if r is not None]
    return [outer, *holes]


def clean_geometry(geometry) -> dict | None:
    """Polygon / MultiPolygon only, rounded to 4 decimals, vertex- and part-capped."""
    if not isinstance(geometry, dict):
        return None
    kind, coordinates = geometry.get("type"), geometry.get("coordinates")
    if kind == "Polygon":
        polygon = _polygon(coordinates)
        return {"type": "Polygon", "coordinates": polygon} if polygon else None
    if kind == "MultiPolygon" and isinstance(coordinates, list):
        parts = [p for p in (_polygon(raw) for raw in coordinates[:MAX_POLYGON_PARTS]) if p]
        return {"type": "MultiPolygon", "coordinates": parts} if parts else None
    return None


def _ring_centre(geometry) -> tuple[float, float] | None:
    """Centre of a small track-point circle (bounding-box midpoint of its outer ring)."""
    if not isinstance(geometry, dict) or geometry.get("type") != "Polygon":
        return None
    coordinates = geometry.get("coordinates")
    if not isinstance(coordinates, list) or not coordinates or not isinstance(coordinates[0], list):
        return None
    points = [p for p in (_lonlat(v) for v in coordinates[0][:2000]) if p is not None]
    if not points:
        return None
    lons, lats = [p[0] for p in points], [p[1] for p in points]
    return round((min(lons) + max(lons)) / 2, 4) + 0.0, round((min(lats) + max(lats)) / 2, 4) + 0.0


def _key_time(key, year: int, from_month: int) -> datetime | None:
    """Track-point key 'MMDDHHMM' (UTC). The year comes from the event start; a Dec->Jan wrap adds one."""
    text = _text(key, 12) or ""
    if not re.fullmatch(r"\d{8}", text):
        return None
    month, day, hour, minute = int(text[:2]), int(text[2:4]), int(text[4:6]), int(text[6:8])
    if month < from_month - 6:
        year += 1
    try:
        return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)
    except ValueError:
        return None


def _class_index(cls: str) -> int:
    match = re.search(r"(\d+)$", cls)
    return int(match.group(1)) if match else 0


def normalize_geometry(payload, event: dict) -> dict:
    """GDACS getgeometry FeatureCollection -> {track, wind_zones, cone}. Never raises on bad input."""
    features = payload.get("features") if isinstance(payload, dict) else None
    features = [f for f in features if isinstance(f, dict)] if isinstance(features, list) else []
    started = _utc(event.get("from"))
    advisory = _utc(event.get("to"))
    year = started.year if started else datetime.now(timezone.utc).year
    from_month = started.month if started else 1

    raw_points: list[tuple[int, tuple[float, float], datetime | None]] = []
    lines: list[dict] = []
    zones: list[dict] = []
    cone = None
    for feature in features[:2000]:
        props = feature.get("properties") if isinstance(feature.get("properties"), dict) else {}
        geometry = feature.get("geometry") if isinstance(feature.get("geometry"), dict) else {}
        cls = _text(props.get("Class"), 60) or ""
        if cls.startswith("Point_Polygon_Point") and len(raw_points) < MAX_TRACK_POINTS:
            centre = _ring_centre(geometry)
            if centre:
                raw_points.append((_class_index(cls), centre, _key_time(props.get("key"), year, from_month)))
        elif cls.startswith("Line_Line") and geometry.get("type") == "LineString" and len(lines) < MAX_LINES:
            coordinates = geometry.get("coordinates")
            ends = [p for p in (_lonlat(v) for v in (coordinates if isinstance(coordinates, list) else [])[:500]) if p]
            if len(ends) >= 2:
                code = (_text(props.get("polygonlabel"), 10) or "").upper()
                lines.append({"start": ends[0], "end": ends[-1], "code": code, "forecast": _truthy(props.get("forecast"))})
        elif cls.startswith("Poly_") and cls[5:].lower() in LEVELS and not props.get("featuretype"):
            clean = clean_geometry(geometry)
            if clean and len(zones) < MAX_WIND_ZONES:
                zones.append({"level": cls[5:].lower(), "label": _text(props.get("polygonlabel"), 40),
                              "geometry": clean})
        elif cls == "Poly_Cones" and cone is None:
            cone = clean_geometry(geometry)

    def near(a: tuple[float, float], b: tuple[float, float]) -> bool:
        return abs(a[0] - b[0]) <= 0.06 and abs(a[1] - b[1]) <= 0.06

    raw_points.sort(key=lambda item: (item[2] or datetime.min.replace(tzinfo=timezone.utc), item[0]))
    track = []
    for index, (_, (lon, lat), when) in enumerate(raw_points):
        into = next((ln for ln in lines if near(ln["end"], (lon, lat))), None)
        out_of = next((ln for ln in lines if near(ln["start"], (lon, lat))), None)
        segment = into or (out_of if index == 0 else None)
        if into is not None:
            forecast = into["forecast"]
        elif when is not None and advisory is not None:
            forecast = when > advisory
        else:
            forecast = False
        code = segment["code"] if segment else ""
        track.append({"lat": lat, "lon": lon, "time": _iso(when), "wind_kmph": None,
                      "category": CATEGORY_LABELS.get(code, code or None), "forecast": forecast})

    if not track and lines:  # no point features: rebuild the path from the segments
        seen: list[tuple[float, float]] = []
        for line in sorted(lines, key=lambda ln: ln["forecast"]):
            for end in (line["start"], line["end"]):
                if not any(near(end, s) for s in seen) and len(seen) < MAX_TRACK_POINTS:
                    seen.append(end)
                    track.append({"lat": end[1], "lon": end[0], "time": None, "wind_kmph": None,
                                  "category": CATEGORY_LABELS.get(line["code"], line["code"] or None),
                                  "forecast": line["forecast"]})
    return {"track": track, "wind_zones": zones, "cone": cone}


# ---------------------------------------------------------------- event list

def in_region(lat: float | None, lon: float | None, countries: list[str], iso3: list[str]) -> bool:
    if any(c.lower() == "india" for c in countries) or "IND" in iso3:
        return True
    if lat is None or lon is None:
        return False
    return REGION["lat_min"] <= lat <= REGION["lat_max"] and REGION["lon_min"] <= lon <= REGION["lon_max"]


def normalize_event(feature) -> dict | None:
    if not isinstance(feature, dict):
        return None
    props = feature.get("properties") if isinstance(feature.get("properties"), dict) else {}
    event_id, episode_id = _int(props.get("eventid")), _int(props.get("episodeid"))
    if event_id is None or episode_id is None:
        return None
    geometry = feature.get("geometry") if isinstance(feature.get("geometry"), dict) else {}
    position = _lonlat(geometry.get("coordinates")) if geometry.get("type") == "Point" else None
    countries = [c.strip() for c in (_text(props.get("country"), 400) or "").split(",") if c.strip()][:20]
    iso3: list[str] = []
    affected = props.get("affectedcountries")
    for item in affected[:30] if isinstance(affected, list) else []:
        if isinstance(item, dict):
            code, name = _text(item.get("iso3"), 3), _text(item.get("countryname"), 60)
            if code:
                iso3.append(code.upper())
            if name and name not in countries:
                countries.append(name)
    severity = props.get("severitydata") if isinstance(props.get("severitydata"), dict) else {}
    unit = (_text(severity.get("severityunit"), 10) or "").lower()
    wind = _num(severity.get("severity")) if unit == "km/h" else None
    lon, lat = position if position else (None, None)
    gdacs_name = _text(props.get("eventname"), 60)
    return {
        "event_id": event_id, "episode_id": episode_id,
        "gdacs_name": gdacs_name, "name": display_name(gdacs_name),
        "alert_level": _level(props.get("alertlevel")) or "green",
        "current": _truthy(props.get("iscurrent")),
        "from": _iso(_utc(props.get("fromdate"))), "to": _iso(_utc(props.get("todate"))),
        "updated": _iso(_utc(props.get("datemodified"))),
        "lat": lat, "lon": lon, "countries": countries[:20],
        "max_wind_kmph": round(wind) if wind is not None and 0 <= wind < 1000 else None,
        "severity_text": _text(severity.get("severitytext"), 160),
        "in_region": in_region(lat, lon, countries, iso3),
    }


def regional_events(payload) -> list[dict]:
    features = payload.get("features") if isinstance(payload, dict) else None
    features = features[:MAX_EVENTS_SCANNED] if isinstance(features, list) else []
    events = [e for e in (normalize_event(f) for f in features) if e and e["in_region"]]
    events.sort(key=lambda e: (not e["current"], -(_utc(e["to"]) or datetime.min.replace(tzinfo=timezone.utc)).timestamp()))
    return events[:MAX_STORMS]


async def _load_events() -> list[dict]:
    today = datetime.now(timezone.utc).date()
    payload = await http.get_json(EVENTS_URL, allow_empty=True, params={
        "eventlist": "TC", "alertlevel": "green;orange;red",
        "fromdate": (today - timedelta(days=LOOKBACK_DAYS)).isoformat(),
        "todate": (today + timedelta(days=1)).isoformat(),
    })
    if payload is None:  # GDACS answers 204 / empty body when nothing matches
        return []
    if not isinstance(payload, dict):
        raise UpstreamError("invalid_json")
    return regional_events(payload)


async def _storm_geometry(event: dict) -> dict | None:
    async def load() -> dict:
        payload = await http.get_json(GEOMETRY_URL, allow_empty=True, params={
            "eventtype": "TC", "eventid": event["event_id"], "episodeid": event["episode_id"]})
        if payload is not None and not isinstance(payload, dict):
            raise UpstreamError("invalid_json")
        return normalize_geometry(payload or {}, event)

    try:
        return await cache.get_or_load(f"wx:gdacs:geom:{event['event_id']}:{event['episode_id']}", load,
                                       ttl=GEOMETRY_TTL, stale_seconds=GEOMETRY_STALE)
    except UpstreamError:
        return None


async def regional_storms() -> dict:
    """Shared (location-independent) storm list. Never raises."""
    try:
        events = await cache.get_or_load("wx:gdacs:events", _load_events, ttl=LIST_TTL, stale_seconds=LIST_STALE)
    except UpstreamError:
        return {"status": "unavailable", "source": SOURCE, "storms": [],
                "message": "GDACS could not be reached. This does not mean there is no cyclone threat."}
    geometries = await asyncio.gather(*(_storm_geometry(e) for e in events))
    storms = []
    for event, geometry in zip(events, geometries):
        track = (geometry or {}).get("track") or []
        if not track and event["lat"] is not None:
            track = [{"lat": event["lat"], "lon": event["lon"], "time": event["to"], "wind_kmph": None,
                      "category": None, "forecast": False}]
        storms.append({
            "id": f"gdacs-{event['event_id']}", "event_id": event["event_id"], "episode_id": event["episode_id"],
            "name": event["name"], "gdacs_name": event["gdacs_name"], "alert_level": event["alert_level"],
            "current": event["current"], "from": event["from"], "to": event["to"], "updated": event["updated"],
            "countries": event["countries"], "max_wind_kmph": event["max_wind_kmph"],
            "severity_text": event["severity_text"], "track": track,
            "wind_zones": (geometry or {}).get("wind_zones") or [], "cone": (geometry or {}).get("cone"),
            "geometry_status": "available" if geometry is not None else "unavailable",
        })
    return {"status": "available", "source": SOURCE, "storms": storms,
            "message": "Tropical cyclones from the last 14 days in the Indian region / North Indian Ocean."}


# ---------------------------------------------------------------- per-location view

def _latest(storm: dict) -> dict | None:
    observed = [p for p in storm["track"] if not p["forecast"]]
    points = observed or storm["track"]
    timed = [p for p in points if p.get("time")]
    return max(timed, key=lambda p: p["time"]) if timed else (points[-1] if points else None)


def locate(storm: dict, lat: float, lon: float) -> dict:
    """Copy of a cached storm with the user's distance and warning-zone hits (cached value is not mutated)."""
    latest = _latest(storm)
    inside = sorted({z["level"] for z in storm["wind_zones"] if geometry_contains(z["geometry"], lon, lat)},
                    key=LEVELS.index)
    inside_cone = geometry_contains(storm.get("cone"), lon, lat)
    return {
        **storm, "latest": latest,
        "distance_km": round(distance_km(lat, lon, latest["lat"], latest["lon"]), 1) if latest else None,
        "inside_zones": inside, "inside_cone": inside_cone,
        "affected_location": storm["current"] and any(level in ("orange", "red") for level in inside),
    }


def _cyclone_point(storm: dict, point: dict, lat: float, lon: float) -> dict:
    return {"cyclone_name": storm["name"], "time": point.get("time"), "hour": None,
            "latitude": point["lat"], "longitude": point["lon"],
            "distance_km": round(distance_km(lat, lon, point["lat"], point["lon"]), 1),
            "wind_kmph": point.get("wind_kmph"), "category": point.get("category")}


def gdacs_payload(gdacs: dict, storms: list[dict], lat: float, lon: float, checked_at: str, imd_result: dict) -> dict:
    """The cyclone endpoint's response built from GDACS, in the same shape as the IMD one (plus `storms`)."""
    current = [s for s in storms if s["current"]]
    observed = [_cyclone_point(s, p, lat, lon) for s in current for p in s["track"] if not p["forecast"]]
    forecast = [_cyclone_point(s, p, lat, lon) for s in current for p in s["track"] if p["forecast"]]
    points = observed + forecast
    inside_labels = [f"{s['name']} {level}" for s in current for level in s["inside_zones"]]
    alerts = [{"type": "gdacs_wind_zone", "severity": f"GDACS {level} wind-impact area", "storm": s["name"],
               "level": level, "affected_location": True, "source": SOURCE}
              for s in current for level in s["inside_zones"] if level in ("orange", "red")]
    active = bool(current)
    if active:
        message = ("GDACS reports a current tropical cyclone in the region. Positions and paths are model and agency "
                   "estimates and can change; follow IMD bulletins and local authorities.")
    else:
        message = ("GDACS reports no current tropical cyclone in the Indian region. This is not a guarantee of "
                   "safety; follow IMD bulletins and local authorities.")
    return {
        "source": SOURCE, "primary": "gdacs", "status": "active" if active else "no_active_system_reported",
        "alerts": alerts, "track": {"observed": observed, "forecast": forecast},
        "wind_areas": sorted({z["level"] for s in current for z in s["wind_zones"]}, key=LEVELS.index),
        "location_inside_wind_area": inside_labels,
        "wind_zones": [{"band": f"{s['name']} · {z['level']}", "geometry": z["geometry"]}
                       for s in current for z in s["wind_zones"]],
        "location_inside_forecast_cone": any(s["inside_cone"] for s in current),
        "nearest_track_point": min(points, key=lambda p: p["distance_km"]) if points else None,
        "forecast_cone_geometry": None,
        "last_checked_at": checked_at, "message": message, "storms": storms,
        "gdacs": {"status": gdacs["status"], "source": SOURCE, "message": gdacs["message"]},
        "imd": {"status": imd_result.get("status"), "message": imd_result.get("message")},
    }


async def cyclone_overview(lat: float, lon: float) -> dict:
    """IMD when its credential is configured and the feed answers; otherwise a working GDACS payload.

    GDACS storms are always attached as `storms` (and `gdacs`) so the map can draw them.
    """
    imd_result, gdacs = await asyncio.gather(imd.get_cyclone_alerts(lat, lon), regional_storms())
    storms = [locate(s, lat, lon) for s in gdacs["storms"]]
    gdacs_summary = {"status": gdacs["status"], "source": SOURCE, "message": gdacs["message"]}
    imd_usable = bool(rc.get("weather.imd_api_authorization_header")) and imd_result.get("status") in (
        "active", "no_active_system_reported")
    imd_has_position = bool(
        (imd_result.get("track") or {}).get("observed")
        or (imd_result.get("track") or {}).get("forecast")
    )
    gdacs_has_current_track = any(storm["current"] and storm["track"] for storm in storms)

    # IMD's cyclone-track API can briefly be empty while another live feed already has
    # the storm's position. Do not let that empty response hide an available map track.
    # Keep IMD as primary whenever it has positions, and retain its explicit no-track
    # status when GDACS has no current storm to show.
    if imd_usable and (imd_has_position or not gdacs_has_current_track):
        return {**imd_result, "primary": "imd", "storms": storms, "gdacs": gdacs_summary}
    if gdacs["status"] == "available":
        return gdacs_payload(gdacs, storms, lat, lon, imd_result.get("last_checked_at")
                             or datetime.now(timezone.utc).isoformat(), imd_result)
    return {**imd_result, "primary": "imd", "storms": storms, "gdacs": gdacs_summary}
