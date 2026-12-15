"""Environmental hazard overview: USGS earthquakes, GloFAS river discharge, forecast indicators, IMD.

Each part degrades independently to a 200 "unavailable … does not indicate safety" block.
"""

import asyncio
from datetime import datetime, timedelta, timezone

from app.core.cache import cache
from app.core.config import settings
from app.modules.weather import http
from app.modules.weather.http import UpstreamError
from app.modules.weather.services import coord_key, round_coord
from app.modules.weather.services.forecast import forecast_payload
from app.modules.weather.services.imd import get_cyclone_alerts

QUAKE_TTL, QUAKE_STALE = 600, 6 * 3600
FLOOD_TTL, FLOOD_STALE = 3600, 24 * 3600
USGS = "USGS ComCat"
GLOFAS = "Open-Meteo Global Flood API (GloFAS)"


def _event(feature: dict) -> dict:
    props = feature.get("properties") or {}
    coordinates = (feature.get("geometry") or {}).get("coordinates") or []
    when = props.get("time")
    try:
        time = datetime.fromtimestamp(when / 1000, timezone.utc).isoformat() if when else None
    except (TypeError, ValueError, OverflowError, OSError):
        time = None
    return {
        "id": feature.get("id"), "magnitude": props.get("mag"), "place": props.get("place"), "time": time,
        "url": props.get("url"), "longitude": coordinates[0] if len(coordinates) > 1 else None,
        "latitude": coordinates[1] if len(coordinates) > 1 else None,
        "depth_km": coordinates[2] if len(coordinates) > 2 else None,
    }


async def earthquake_events(lat: float, lon: float, radius_km: float) -> dict:
    rlat, rlon, radius = round_coord(lat), round_coord(lon), max(1, round(radius_km))

    async def load() -> list[dict]:
        now = datetime.now(timezone.utc)
        payload = await http.get_json(settings.usgs_earthquake_url, params={
            "format": "geojson", "starttime": (now - timedelta(days=30)).date().isoformat(),
            "endtime": now.date().isoformat(), "latitude": f"{rlat:.2f}", "longitude": f"{rlon:.2f}",
            "maxradiuskm": radius, "minmagnitude": 2.5, "orderby": "time", "eventtype": "earthquake", "limit": 200,
        })
        if not isinstance(payload, dict):
            raise UpstreamError("invalid_json")
        return [_event(f) for f in payload.get("features") or [] if isinstance(f, dict)]

    try:
        events = await cache.get_or_load(f"wx:quakes:{coord_key(lat, lon)}:{radius}", load,
                                         ttl=QUAKE_TTL, stale_seconds=QUAKE_STALE)
    except UpstreamError:
        return {"status": "unavailable", "source": USGS, "events": [],
                "message": "The earthquake catalog could not be reached. This does not indicate safety."}
    return {"status": "available", "source": USGS, "events": events,
            "message": "Recent catalog events for the selected radius. This is not an earthquake prediction or all-clear."}


async def flood_forecast(lat: float, lon: float) -> dict:
    rlat, rlon = round_coord(lat), round_coord(lon)

    async def load() -> dict:
        payload = await http.get_json(settings.open_meteo_flood_url, params={
            "latitude": f"{rlat:.2f}", "longitude": f"{rlon:.2f}",
            "daily": "river_discharge,river_discharge_mean,river_discharge_max",
            "forecast_days": 7, "timezone": "auto",
        })
        if not isinstance(payload, dict):
            raise UpstreamError("invalid_json")
        return {"timezone": payload.get("timezone"), "daily": payload.get("daily") or {}}

    try:
        data = await cache.get_or_load(f"wx:flood:{coord_key(lat, lon)}", load,
                                       ttl=FLOOD_TTL, stale_seconds=FLOOD_STALE)
    except UpstreamError:
        return {"status": "unavailable", "source": GLOFAS, "daily": {},
                "message": "River-discharge model data is unavailable. This does not indicate safety."}
    return {"status": "available", "source": GLOFAS, "timezone": data["timezone"], "daily": data["daily"],
            "message": "Modelled river discharge only; no local danger threshold or official flood warning is inferred."}


WEATHER_KEYS = ("time", "precipitation_sum", "precipitation_probability_max", "snowfall_sum",
                "temperature_2m_min", "wind_speed_10m_max", "wind_gusts_10m_max", "weather_code")


async def hazard_overview(lat: float, lon: float, radius_km: float) -> dict:
    quakes, flood, weather_result, official = await asyncio.gather(
        earthquake_events(lat, lon, radius_km), flood_forecast(lat, lon),
        forecast_payload(lat, lon), get_cyclone_alerts(lat, lon), return_exceptions=True,
    )
    if isinstance(weather_result, BaseException):
        weather = {"status": "unavailable", "source": "Open-Meteo", "daily": {},
                   "message": "Weather hazard indicators are unavailable. This does not indicate safety."}
    else:
        daily = weather_result.get("daily", {})
        weather = {"status": "available", "source": "Open-Meteo forecast", "timezone": weather_result.get("timezone"),
                   "daily": {key: daily.get(key, []) for key in WEATHER_KEYS},
                   "message": "Forecast indicators only. They are not official hazard warnings."}
    return {
        "latitude": lat, "longitude": lon, "radius_km": radius_km,
        "earthquakes": quakes if isinstance(quakes, dict) else {
            "status": "unavailable", "source": USGS, "events": [],
            "message": "The earthquake catalog is unavailable. This does not indicate safety.",
        },
        "flood": flood if isinstance(flood, dict) else {
            "status": "unavailable", "source": GLOFAS, "daily": {},
            "message": "River-discharge model data is unavailable. This does not indicate safety.",
        },
        "weather_forecast": weather,
        "landslides": {"status": "not_configured", "source": "Geological Survey of India (GSI)", "events": [],
                       "message": "No verified machine-readable GSI landslide warning feed is configured. Check GSI and local disaster authorities."},
        "official_weather_warnings": official if isinstance(official, dict) else {
            "status": "unavailable", "source": "IMD", "alerts": [],
            "message": "The official warning feed is unavailable. Missing data is not an all-clear.",
        },
    }
