"""India Meteorological Department feeds and cyclone alerts.

The IMD credential is sent only as a request header to the fixed IMD URLs from settings. It is never
returned, logged, or part of a cache key. Raw IMD payloads are shared by everyone (not per-user data);
location-specific values (distances, polygon hits) are computed per request from the cached payloads.
"""

import asyncio
import hashlib
from datetime import datetime, timezone
from math import asin, cos, radians, sin, sqrt

from app.core.cache import cache
from app.core.config import settings
from app.core import runtime_config as rc
from app.modules.weather import http
from app.modules.weather.http import UpstreamError
from app.modules.weather.services import round_coord

IMD_TTL = 300               # 5 min
IMD_STALE = 6 * 3600
SOURCE = "India Meteorological Department (IMD)"

# Paths below are named in IMD's public API reference. Radar and lightning are
# listed in its index but have no request path/parameter schema in that reference.
IMD_FEEDS = {
    "city-forecast": ("cityforecast", "id"),
    "city-forecast-with-location": ("cityforecastloc", "id"),
    "current-weather": ("current_wx", "id"),
    "district-nowcast": ("districtnowcast", "id"),
    "station-nowcast": ("stationnowcast", "id"),
    "district-rainfall": ("districtrainfall", "id"),
    "district-warning": ("districtwarning", "id"),
    "state-rainfall": ("staterainfall", "id"),
    "aws-arg-observations": ("aws_data", "id"),
    "river-basin-qpf": ("basinqpf", "id"),
    "port-warning": ("portwarning", "id"),
    "sea-area-bulletin": ("seabulletin", "id"),
    "coastal-bulletin": ("coastalbulletin", "id"),
    "subdivision-warning": ("subdivisionwarning", None),
    "sun-moon": ("sunmoon", None),
    "subdivision-rainfall-forecast": ("subdivision_rainfall_forecast", None),
    "state-district-rainfall-forecast": ("state_district_rainfall_forecast", "id"),
    "city-forecast-mapping": ("cityforecast_mapping", None),
    "cyclone-track": ("cyclone_track", None),
    "cyclone-wind-warning": ("cyclone_wind", None),
    "cyclone-cone": ("cyclone_cou", None),
}

FEED_NAMES = {
    "city-forecast": ("City weather forecast · 7 days", "Forecast"),
    "city-forecast-with-location": ("City forecast with station coordinates", "Forecast"),
    "subdivision-rainfall-forecast": ("Subdivision rainfall forecast · 7 days", "Forecast"),
    "state-district-rainfall-forecast": ("State and district rainfall forecast · 5 days", "Forecast"),
    "current-weather": ("Current weather by station", "Current weather"),
    "district-nowcast": ("District nowcast", "Nowcast"),
    "station-nowcast": ("Station nowcast", "Nowcast"),
    "aws-arg-observations": ("AWS / ARG observations", "Observations"),
    "district-warning": ("District warnings", "Warnings"),
    "subdivision-warning": ("Subdivision warnings", "Warnings"),
    "district-rainfall": ("District rainfall", "Rainfall"),
    "state-rainfall": ("State rainfall", "Rainfall"),
    "river-basin-qpf": ("River basin quantitative precipitation forecast", "Rainfall"),
    "port-warning": ("Port warning", "Marine"),
    "sea-area-bulletin": ("Sea area bulletin", "Marine"),
    "coastal-bulletin": ("Coastal bulletin", "Marine"),
    "sun-moon": ("Sunrise, sunset, moonrise and moonset", "Astronomy"),
    "city-forecast-mapping": ("City forecast station mapping", "Reference data"),
    "cyclone-track": ("Cyclone track", "Cyclone"),
    "cyclone-wind-warning": ("Cyclone wind warning polygons", "Cyclone"),
    "cyclone-cone": ("Cyclone cone of uncertainty", "Cyclone"),
}

# The public reference index contains these products, but does not publish a
# request path and query schema for them. Keep them visible without guessing.
IMD_UNDOCUMENTED_FEEDS = [
    {"id": "all-india-weather-bulletin", "name": "All India Weather Forecast Bulletin", "category": "Forecast"},
    {"id": "mausamgram-location-weather", "name": "Weather at your location (Mausamgram)", "category": "Forecast"},
    {"id": "fishermen-warning", "name": "Fishermen Warning", "category": "Marine"},
    {"id": "highway-nowcast-warning", "name": "Highway Nowcast Warning", "category": "Highway"},
    {"id": "highway-five-day-warning", "name": "Highway Warning · 5 Days", "category": "Highway"},
    {"id": "radar-image", "name": "Radar Image API", "category": "Radar & Lightning"},
    {"id": "lightning-data", "name": "Lightning Data API", "category": "Radar & Lightning"},
    {"id": "agromet-advisory", "name": "Agromet Advisory", "category": "Agriculture"},
    {"id": "seasonal-rainfall-forecast", "name": "Seasonal Rainfall Forecast", "category": "Forecast"},
]


def feed_catalogue() -> dict:
    documented = [{"id": key, "name": FEED_NAMES.get(key, (key, "Other"))[0],
                   "category": FEED_NAMES.get(key, (key, "Other"))[1], "path": path, "supported": True}
                  for key, (path, _) in IMD_FEEDS.items()]
    undocumented = [{**feed, "supported": False,
                     "message": "The public reference index lists this product but does not publish its request path and parameters."}
                    for feed in IMD_UNDOCUMENTED_FEEDS]
    return {"source": "IMD public API reference", "reference_url": "https://api.imd.gov.in/public/api_reference.html",
            "feeds": documented + undocumented}


def _headers() -> dict[str, str]:
    return {rc.get("weather.imd_api_auth_header_name"): rc.get("weather.imd_api_authorization_header")}


async def _cached_imd(key: str, url: str, params: dict | None = None):
    async def load():
        payload = await http.get_json(url, params=params, headers=_headers())
        if not isinstance(payload, (dict, list)):
            raise UpstreamError("invalid_json")
        return payload
    return await cache.get_or_load(key, load, ttl=IMD_TTL, stale_seconds=IMD_STALE)


async def get_imd_feed(feed: str, identifier: str | None, station_id: str | None,
                       latitude: float, longitude: float) -> dict:
    """`feed` must be in IMD_FEEDS (the router enforces the allowlist)."""
    if not rc.get("weather.imd_api_authorization_header"):
        return {"status": "credentials_required", "source": "India Meteorological Department", "feed": feed,
                "message": "Configure an IMD-issued API authorization header in the backend environment."}
    path, id_parameter = IMD_FEEDS[feed]
    params: dict = {}
    if feed == "sun-moon":
        params = {"lat": f"{round_coord(latitude):.2f}", "lon": f"{round_coord(longitude):.2f}"}
    elif id_parameter and identifier:
        params[id_parameter] = identifier
    if feed == "aws-arg-observations" and station_id:
        params["sid"] = station_id
    digest = hashlib.sha256(repr(sorted(params.items())).encode()).hexdigest()[:32]
    try:
        payload = await _cached_imd(f"wx:imd:feed:{feed}:{digest}",
                                    f"{settings.imd_api_base_url.rstrip('/')}/{path}", params)
    except UpstreamError as exc:
        if exc.status_code == 401:
            return {"status": "unauthorized", "source": "India Meteorological Department", "feed": feed,
                    "message": "IMD rejected the configured API credential. Check its authorized header format and feed access."}
        if exc.status_code is not None:
            return {"status": "unavailable", "source": "India Meteorological Department", "feed": feed,
                    "message": f"IMD returned HTTP {exc.status_code}."}
        return {"status": "unavailable", "source": "India Meteorological Department", "feed": feed,
                "message": "The IMD feed could not be reached or did not return valid JSON."}
    return {"status": "available", "source": "India Meteorological Department", "feed": feed,
            "requested_at": datetime.now(timezone.utc).isoformat(), "data": payload}


# ---------------------------------------------------------------- cyclone alerts

def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    value = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 6371 * 2 * asin(sqrt(min(1.0, value)))


def point_in_ring(lon: float, lat: float, ring: list) -> bool:
    inside = False
    if not isinstance(ring, list) or len(ring) < 3:
        return False
    j = len(ring) - 1
    for i, point in enumerate(ring):
        try:
            xi, yi = float(point[0]), float(point[1])
            xj, yj = float(ring[j][0]), float(ring[j][1])
        except (TypeError, ValueError, IndexError):
            return False
        if (yi > lat) != (yj > lat):
            cross = (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi
            if lon < cross:
                inside = not inside
        j = i
    return inside


def geometry_contains(geometry: dict | None, lon: float, lat: float) -> bool:
    if not isinstance(geometry, dict):
        return False
    kind, coordinates = geometry.get("type"), geometry.get("coordinates") or []
    polygons = [coordinates] if kind == "Polygon" else coordinates if kind == "MultiPolygon" else []
    for polygon in polygons:
        if polygon and point_in_ring(lon, lat, polygon[0]) and not any(
                point_in_ring(lon, lat, hole) for hole in polygon[1:]):
            return True
    return False


def normalize_track(payload: dict, lat: float, lon: float) -> dict:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    result: dict[str, list] = {"observed": [], "forecast": []}
    for track_type in result:
        for item in data.get(track_type, []) or []:
            try:
                point_lat, point_lon = float(item["lat"]), float(item["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            result[track_type].append({
                "cyclone_name": item.get("CYCLONE_NAME"),
                "time": item.get("Date/Time") or item.get("DateTime") or item.get("date_time"),
                "hour": item.get("Hour"),
                "latitude": point_lat, "longitude": point_lon,
                "distance_km": round(distance_km(lat, lon, point_lat, point_lon), 1),
                "wind_kmph": item.get("Mean MSW (kmph)") or item.get("MSW range (kmph)"),
                "category": item.get("Category"),
            })
    return result


async def get_cyclone_alerts(lat: float, lon: float) -> dict:
    checked_at = datetime.now(timezone.utc).isoformat()
    empty_track = {"observed": [], "forecast": []}
    if not rc.get("weather.imd_api_authorization_header"):
        return {"source": SOURCE, "status": "credentials_required", "alerts": [], "track": empty_track,
                "last_checked_at": checked_at, "integration_enabled": settings.imd_alerts_enabled,
                "message": "IMD's documented cyclone APIs return HTTP 401 without an authorized API credential. Register with IMD and configure the authorized header name/value. This does not mean there is no cyclone threat."}
    if not settings.imd_alerts_enabled:
        return {"source": SOURCE, "status": "disabled_by_config", "alerts": [], "track": empty_track,
                "last_checked_at": checked_at, "integration_enabled": False,
                "message": "The IMD credential is configured but IMD_ALERTS_ENABLED is false. Enable the feed in backend settings. No all-clear is implied."}

    urls = {"track": settings.imd_alerts_feed_url, "wind": settings.imd_cyclone_wind_url,
            "cone": settings.imd_cyclone_cone_url}
    names = [name for name, url in urls.items() if url]
    results = await asyncio.gather(*(_cached_imd(f"wx:imd:cyclone:{name}", urls[name]) for name in names),
                                   return_exceptions=True)
    payloads = {name: value for name, value in zip(names, results) if isinstance(value, dict)}
    if not payloads:
        unauthorized = any(isinstance(err, UpstreamError) and err.status_code == 401 for err in results)
        return {"source": SOURCE, "status": "credentials_required" if unauthorized else "unavailable",
                "alerts": [], "track": empty_track, "last_checked_at": checked_at,
                "message": "IMD rejected the configured credential (HTTP 401). Check the credential format, header name and access with IMD." if unauthorized else
                           "IMD cyclone feeds could not be reached. This does not mean there is no cyclone threat."}

    track_payload = payloads.get("track", {})
    track = normalize_track(track_payload, lat, lon)
    wind_data = payloads.get("wind", {}).get("data")
    wind_data = wind_data if isinstance(wind_data, dict) else {}
    wind_impact = [band for band, geometry in wind_data.items() if geometry_contains(geometry, lon, lat)]
    cone_geometry = payloads.get("cone", {}).get("data")
    cone_impact = geometry_contains(cone_geometry, lon, lat)
    all_points = track["observed"] + track["forecast"]
    nearest = min(all_points, key=lambda point: point["distance_km"]) if all_points else None
    alerts = []
    if wind_impact:
        alerts.append({"type": "official_wind_area", "severity": "official IMD wind-area polygon",
                       "bands": wind_impact, "affected_location": True, "source": SOURCE})
    if cone_impact:
        alerts.append({"type": "official_forecast_cone", "severity": "official IMD forecast cone",
                       "affected_location": True, "source": SOURCE})
    is_active = bool(all_points or wind_data or cone_geometry)
    status = "active" if is_active else "no_active_system_reported"
    message = ("IMD cyclone track/warning data is present. Check the issue times and official bulletin; forecast paths can change." if is_active else
               "The authenticated IMD feed currently reports no cyclone track. This feed result is not a guarantee of safety.")
    return {"source": SOURCE, "status": status, "alerts": alerts, "track": track,
            "wind_areas": list(wind_data.keys()), "location_inside_wind_area": wind_impact,
            "wind_zones": [{"band": band, "geometry": geometry} for band, geometry in wind_data.items()],
            "location_inside_forecast_cone": cone_impact, "nearest_track_point": nearest,
            "forecast_cone_geometry": cone_geometry,
            "provider_counts": track_payload.get("totalCount"), "last_checked_at": checked_at,
            "message": message, "satellite": {"status": "not_configured", "source": "ISRO MOSDAC",
                                              "message": "Satellite imagery is a separate authenticated product and is not included in the IMD track feed."}}
