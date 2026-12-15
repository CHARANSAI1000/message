"""The tools outside assistants may use. Each one needs: the module's platform switch, the admin's tool
switch, and a scope the user approved. Only the user's OWN data is ever reachable (every query is scoped by
the token's user). Lost mode, erase, messages and contacts are deliberately not offered at all.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.exceptions import AppError
from app.modules.admin import features
from app.modules.devices import crypto
from app.modules.devices.models import Device, DeviceLocation
from app.modules.devices.service import ONLINE_WINDOW
from app.modules.mcp.models import McpRingRequest, McpToolSetting
from app.modules.mcp.oauth import Principal
from app.modules.weather.services import forecast as fc
from app.modules.weather.services import gdacs, hazards, locations

RING_REQUEST_TTL = timedelta(minutes=10)
MAX_PENDING_RINGS = 5


class ToolError(Exception):
    """Shown to the assistant as an MCP tool error (isError: true)."""


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    scope: str
    feature: str  # platform module switch
    default: bool
    input_schema: dict
    handler: Callable[[Principal, dict], Awaitable[dict]]
    read_only: bool = True


# ---------------------------------------------------------------- argument helpers
LAT_LON = {
    "lat": {"type": "number", "minimum": -90, "maximum": 90,
            "description": "Latitude. Omit lat and lon to use the user's saved default place."},
    "lon": {"type": "number", "minimum": -180, "maximum": 180, "description": "Longitude."},
}


def _schema(props: dict, required: list[str] | None = None) -> dict:
    out = {"type": "object", "properties": props, "additionalProperties": False}
    if required:
        out["required"] = required
    return out


def _number(args: dict, key: str, default: float | None, low: float, high: float, *, exclusive_low=False) -> float | None:
    value = args.get(key, default)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ToolError(f"'{key}' must be a number.")
    if value < low or value > high or (exclusive_low and value == low):
        raise ToolError(f"'{key}' must be between {low} and {high}.")
    return float(value)


def _int(args: dict, key: str, default: int, low: int, high: int) -> int:
    value = args.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) and not (isinstance(value, float) and value.is_integer()):
        raise ToolError(f"'{key}' must be a whole number.")
    value = int(value)
    if not low <= value <= high:
        raise ToolError(f"'{key}' must be between {low} and {high}.")
    return value


def _only(args: dict, allowed: set[str]) -> None:
    extra = set(args) - allowed
    if extra:
        raise ToolError(f"Unknown argument(s): {', '.join(sorted(extra))[:200]}.")


def _default_place(user_id: uuid.UUID) -> dict:
    with SessionLocal() as db:
        place = locations.list_locations(db, user_id)[0]  # default first (created on first use)
        return {"name": place.name, "lat": place.latitude, "lon": place.longitude}


async def _place(principal: Principal, args: dict) -> tuple[float, float, dict]:
    lat = _number(args, "lat", None, -90, 90)
    lon = _number(args, "lon", None, -180, 180)
    if (lat is None) != (lon is None):
        raise ToolError("Give both lat and lon, or neither to use the saved default place.")
    if lat is not None:
        return lat, lon, {"latitude": lat, "longitude": lon, "source": "given"}
    place = await run_in_threadpool(_default_place, principal.user_id)
    return place["lat"], place["lon"], {"name": place["name"], "latitude": place["lat"], "longitude": place["lon"],
                                        "source": "user's saved default place"}


# ---------------------------------------------------------------- weather tools
async def weather_current(p: Principal, args: dict) -> dict:
    _only(args, {"lat", "lon"})
    lat, lon, place = await _place(p, args)
    data = await fc.get_forecast(lat, lon, 1)
    return {"source": "Open-Meteo", "location": place, "timezone": data.get("timezone"),
            "current": data.get("current", {}), "units": data.get("current_units", {})}


async def weather_forecast(p: Principal, args: dict) -> dict:
    _only(args, {"lat", "lon", "days"})
    days = _int(args, "days", 3, 1, 7)
    lat, lon, place = await _place(p, args)
    data = await fc.get_forecast(lat, lon, days)
    return {"source": "Open-Meteo", "location": place, "timezone": data.get("timezone"), "days": days,
            "daily": data.get("daily", {}), "units": data.get("daily_units", {})}


async def solar_estimate(p: Principal, args: dict) -> dict:
    _only(args, {"lat", "lon", "panel_watts"})
    watts = _number(args, "panel_watts", 1000, 0, 100000, exclusive_low=True)
    lat, lon, place = await _place(p, args)
    result = fc.calculate_solar_forecast(await fc.get_forecast(lat, lon, 7), watts, settings.solar_system_efficiency)
    return {"location": place, "panel_watts": watts, "system_efficiency": settings.solar_system_efficiency,
            "daily": result["daily"],
            "seven_day_estimate_kwh": round(sum(d["estimated_energy_kwh"] for d in result["daily"]), 3),
            "method": result["method"]}


def _scalars(item: Any) -> Any:
    """Drop map geometry (large polygons) and nested lists from storm records; keep the readable facts."""
    if isinstance(item, dict):
        return {k: v for k, v in item.items() if not isinstance(v, (dict, list)) or k in ("inside_zones",)}
    return item


async def cyclone_alerts(p: Principal, args: dict) -> dict:
    _only(args, {"lat", "lon"})
    lat, lon, place = await _place(p, args)
    data = await gdacs.cyclone_overview(lat, lon)
    keep = ("source", "primary", "status", "alerts", "location_inside_wind_area", "location_inside_forecast_cone",
            "nearest_track_point", "last_checked_at", "message")
    out = {k: data.get(k) for k in keep if k in data}
    out["storms"] = [_scalars(s) for s in (data.get("storms") or [])][:10]
    out["location"] = place
    return out


async def hazards_tool(p: Principal, args: dict) -> dict:
    _only(args, {"lat", "lon", "radius_km"})
    radius = _number(args, "radius_km", 300, 1, 20000)
    lat, lon, place = await _place(p, args)
    data = await hazards.hazard_overview(lat, lon, radius)
    quakes = data.get("earthquakes")
    if isinstance(quakes, dict) and isinstance(quakes.get("events"), list):
        data["earthquakes"] = {**quakes, "events": quakes["events"][:20]}
    data["location"] = place
    return data


# ---------------------------------------------------------------- device tools (own devices only)
def _uuid(args: dict, key: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(args.get(key, "")))
    except ValueError:
        raise ToolError(f"'{key}' must be a device id from devices_list.") from None


def _own(db: Session, user_id: uuid.UUID, device_id: uuid.UUID) -> Device:
    device = db.scalar(select(Device).where(Device.id == device_id, Device.user_id == user_id))
    if device is None:
        raise ToolError("Device not found. Use devices_list to get the user's device ids.")
    return device


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _devices_list(p: Principal) -> dict:
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        devices = db.scalars(select(Device).where(Device.user_id == p.user_id)
                             .order_by(Device.last_seen_at.desc().nulls_last(), Device.created_at.desc()))
        return {"devices": [{
            "id": str(d.id), "name": d.name, "platform": d.platform, "model": d.model,
            "online": bool(d.session_id and d.last_seen_at and now - d.last_seen_at < ONLINE_WINDOW),
            "signed_in": d.session_id is not None, "battery_pct": d.battery_pct, "charging": d.charging,
            "last_seen_at": _iso(d.last_seen_at),
        } for d in devices]}


async def devices_list(p: Principal, args: dict) -> dict:
    _only(args, set())
    return await run_in_threadpool(_devices_list, p)


def _last_location(p: Principal, device_id: uuid.UUID) -> dict:
    with SessionLocal() as db:
        device = _own(db, p.user_id, device_id)
        if not device.find_enabled:
            raise ToolError("Find My Device is turned off on this device, so its location isn't shared.")
        rows = db.scalars(select(DeviceLocation).where(DeviceLocation.device_id == device.id)
                          .order_by(DeviceLocation.recorded_at.desc()).limit(5))
        for row in rows:
            point = crypto.decrypt(row.device_id, row.nonce, row.ciphertext)
            if point:
                return {"device": {"id": str(device.id), "name": device.name},
                        "location": {"latitude": point["lat"], "longitude": point["lon"],
                                     "accuracy_m": point.get("acc"), "source": row.source,
                                     "recorded_at": _iso(row.recorded_at)}}
        return {"device": {"id": str(device.id), "name": device.name}, "location": None,
                "message": "No location has been reported by this device yet."}


async def device_last_location(p: Principal, args: dict) -> dict:
    _only(args, {"device_id"})
    return await run_in_threadpool(_last_location, p, _uuid(args, "device_id"))


def _request_ring(p: Principal, device_id: uuid.UUID, seconds: int) -> dict:
    from app.core.realtime import hub

    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        device = _own(db, p.user_id, device_id)
        if device.session_id is None:
            raise ToolError("This device is signed out, so it can't ring.")
        if not device.find_enabled:
            raise ToolError("Find My Device is turned off on this device.")
        pending = db.scalar(select(func.count()).select_from(McpRingRequest).where(
            McpRingRequest.user_id == p.user_id, McpRingRequest.status == "pending", McpRingRequest.expires_at > now))
        if pending >= MAX_PENDING_RINGS:
            raise ToolError("There are already several ring requests waiting for the user's approval.")
        req = McpRingRequest(user_id=p.user_id, device_id=device.id, grant_id=p.grant_id, client_name=p.client_name,
                             seconds=seconds, expires_at=now + RING_REQUEST_TTL)
        db.add(req)
        db.commit()
        hub.notify([p.user_id], {"type": "mcp_ring_request"})
        return {"status": "waiting_for_user_approval", "request_id": str(req.id), "device": device.name,
                "expires_in_seconds": int(RING_REQUEST_TTL.total_seconds()),
                "message": (f"Nothing is ringing yet. Ask the user to open ForYou → Settings → Connected apps and "
                            f"approve the request to ring \"{device.name}\" within 10 minutes. "
                            "It rings only after they approve it there.")}


async def device_ring(p: Principal, args: dict) -> dict:
    _only(args, {"device_id", "seconds"})
    return await run_in_threadpool(_request_ring, p, _uuid(args, "device_id"), _int(args, "seconds", 30, 5, 120))


# ---------------------------------------------------------------- registry
DEVICE_ID = {"device_id": {"type": "string", "format": "uuid", "description": "A device id from devices_list."}}

TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("weather_current", "Current weather", "Current weather conditions (temperature, humidity, wind, rain, cloud) "
         "for a place, or the user's saved default place.", "weather:read", "weather", True,
         _schema(LAT_LON), weather_current),
    Tool("weather_forecast", "Weather forecast", "Daily weather forecast for 1-7 days for a place, or the user's "
         "saved default place.", "weather:read", "weather", True,
         _schema({**LAT_LON, "days": {"type": "integer", "minimum": 1, "maximum": 7, "default": 3}}), weather_forecast),
    Tool("solar_estimate", "Solar energy estimate", "Estimated daily solar energy (kWh) for the next 7 days for a "
         "panel of the given size, from the irradiance forecast. An estimate, not measured production.",
         "weather:read", "weather", True,
         _schema({**LAT_LON, "panel_watts": {"type": "number", "exclusiveMinimum": 0, "maximum": 100000,
                                              "default": 1000, "description": "Panel nameplate power in watts."}}),
         solar_estimate),
    Tool("cyclone_alerts", "Cyclone alerts", "Tropical cyclone status near a place (GDACS/IMD), including whether the "
         "place is inside a wind-impact area. Not an official warning.", "weather:read", "weather", True,
         _schema(LAT_LON), cyclone_alerts),
    Tool("hazards", "Natural hazards", "Recent earthquakes, river-flood indicators and weather hazard indicators "
         "around a place. Missing data is not an all-clear.", "weather:read", "weather", True,
         _schema({**LAT_LON, "radius_km": {"type": "number", "minimum": 1, "maximum": 20000, "default": 300}}),
         hazards_tool),
    Tool("devices_list", "List my devices", "The user's own devices: id, name, type, online, battery and last seen. "
         "No locations.", "devices:read", "devices", True, _schema({}), devices_list),
    Tool("device_last_location", "Device's last location", "The last reported location of one of the user's own "
         "devices.", "devices:location", "devices", False, _schema(DEVICE_ID, ["device_id"]), device_last_location),
    Tool("device_ring", "Ring a device", "Ask to ring one of the user's own devices. The user must approve it in the "
         "ForYou app first; nothing rings until they do.", "devices:ring", "devices", False,
         _schema({**DEVICE_ID, "seconds": {"type": "integer", "minimum": 5, "maximum": 120, "default": 30}},
                 ["device_id"]), device_ring, read_only=False),
]}


def switches(db: Session) -> dict[str, bool]:
    values = {name: tool.default for name, tool in TOOLS.items()}
    for row in db.scalars(select(McpToolSetting)):
        if row.tool in values:
            values[row.tool] = row.enabled
    return values


def available(db: Session, principal: Principal) -> list[Tool]:
    """Tools this token may see and call right now."""
    on = switches(db)
    flags = features.current()
    return [t for t in TOOLS.values() if on[t.name] and flags.get(t.feature, False) and t.scope in principal.scopes]


def describe(tool: Tool) -> dict:
    return {"name": tool.name, "title": tool.title, "description": tool.description, "inputSchema": tool.input_schema,
            "annotations": {"title": tool.title, "readOnlyHint": tool.read_only, "destructiveHint": False,
                            "idempotentHint": tool.read_only, "openWorldHint": tool.feature == "weather"}}


async def call(tool: Tool, principal: Principal, args: dict) -> dict:
    try:
        return await tool.handler(principal, args)
    except AppError as exc:  # e.g. weather provider unavailable (503) — a tool error, not an HTTP error
        raise ToolError(exc.detail) from None
