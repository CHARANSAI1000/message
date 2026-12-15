"""Open-Meteo forecast (one cached 7-day fetch per ~1 km cell), solar estimates and reports."""

from app.core.cache import cache
from app.core.config import settings
from app.core.exceptions import ServiceUnavailable
from app.modules.weather import http
from app.modules.weather.http import UpstreamError
from app.modules.weather.services import coord_key, round_coord

FORECAST_TTL = 600            # 10 min
FORECAST_STALE = 6 * 3600     # serve up to 6 h old data while the provider is down
FORECAST_DAYS = 7

CURRENT_FIELDS = ("temperature_2m,apparent_temperature,relative_humidity_2m,pressure_msl,precipitation,"
                  "cloud_cover,wind_speed_10m,wind_direction_10m,wind_gusts_10m")
HOURLY_FIELDS = ("temperature_2m,relative_humidity_2m,precipitation_probability,precipitation,cloud_cover,"
                 "wind_speed_10m,wind_direction_10m,wind_gusts_10m,shortwave_radiation")
DAILY_FIELDS = ("temperature_2m_max,temperature_2m_min,sunrise,sunset,precipitation_sum,"
                "precipitation_probability_max,snowfall_sum,weather_code,wind_speed_10m_max,"
                "wind_gusts_10m_max,shortwave_radiation_sum")

UNAVAILABLE = "Weather data is temporarily unavailable. Please try again in a few minutes."


async def _load_forecast(lat: float, lon: float) -> dict:
    payload = await http.get_json(f"{settings.open_meteo_base_url.rstrip('/')}/forecast", params={
        "latitude": f"{lat:.2f}", "longitude": f"{lon:.2f}",
        "current": CURRENT_FIELDS, "hourly": HOURLY_FIELDS, "daily": DAILY_FIELDS,
        "timezone": "auto", "forecast_days": FORECAST_DAYS,
    })
    if not isinstance(payload, dict) or not isinstance(payload.get("daily"), dict):
        raise UpstreamError("invalid_json")
    return payload


async def forecast_payload(lat: float, lon: float) -> dict:
    """The shared 7-day payload for this cell. Raises UpstreamError if unavailable and nothing is cached."""
    rlat, rlon = round_coord(lat), round_coord(lon)
    return await cache.get_or_load(f"wx:forecast:{coord_key(lat, lon)}", lambda: _load_forecast(rlat, rlon),
                                   ttl=FORECAST_TTL, stale_seconds=FORECAST_STALE)


def slice_days(payload: dict, days: int) -> dict:
    """What Open-Meteo would have returned for forecast_days=days, cut from the 7-day payload."""
    days = max(1, min(days, FORECAST_DAYS))
    if days == FORECAST_DAYS:
        return payload
    out = dict(payload)
    for section, length in (("daily", days), ("hourly", days * 24)):
        block = payload.get(section)
        if isinstance(block, dict):
            out[section] = {k: (v[:length] if isinstance(v, list) else v) for k, v in block.items()}
    return out


async def get_forecast(lat: float, lon: float, days: int = FORECAST_DAYS) -> dict:
    """Forecast for endpoints: raises 503 (friendly message) when nothing can be served."""
    try:
        payload = await forecast_payload(lat, lon)
    except UpstreamError:
        raise ServiceUnavailable(UNAVAILABLE, code="weather_unavailable", headers={"Retry-After": "60"}) from None
    return slice_days(payload, days)


def calculate_solar_forecast(weather: dict, panel_watts: float, efficiency: float) -> dict:
    daily = weather.get("daily", {})
    hourly = weather.get("hourly", {})
    radiation = hourly.get("shortwave_radiation", [])
    times = hourly.get("time", [])
    # Shortwave radiation is W/m². A simple hourly energy estimate scales
    # panel nameplate output by irradiance/1000 and system efficiency.
    hourly_estimates = []
    for time, irradiance in zip(times, radiation):
        irradiance = max(0.0, _num(irradiance))
        power = panel_watts * min(irradiance / 1000.0, 1.0) * efficiency
        hourly_estimates.append({"time": time, "irradiance_w_m2": irradiance,
                                 "estimated_power_w": round(power, 2),
                                 "estimated_energy_wh": round(power, 2)})
    daily_estimates = []
    for date, irradiation in zip(daily.get("time", []), daily.get("shortwave_radiation_sum", [])):
        # Open-Meteo daily shortwave_radiation_sum is MJ/m²; convert to kWh/m².
        peak_sun_hours = _num(irradiation) / 3.6
        energy = panel_watts * peak_sun_hours * efficiency
        daily_estimates.append({"date": date, "peak_sun_hours": round(peak_sun_hours, 2),
                                "estimated_energy_wh": round(energy, 1),
                                "estimated_energy_kwh": round(energy / 1000, 3)})
    return {"panel_watts": panel_watts, "system_efficiency": efficiency,
            "hourly": hourly_estimates, "daily": daily_estimates,
            "method": "Irradiance-based estimate; not measured production"}


def _num(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _value(source: dict, key: str, index: int):
    values = source.get(key, [])
    return values[index] if isinstance(values, list) and index < len(values) else None


async def report(days: int, lat: float, lon: float, panel_watts: float) -> dict:
    weather = await get_forecast(lat, lon, days)
    solar = calculate_solar_forecast(weather, panel_watts, settings.solar_system_efficiency)
    daily = weather.get("daily", {})
    result = []
    for index, date in enumerate(daily.get("time", [])):
        solar_day = solar["daily"][index] if index < len(solar["daily"]) else None
        result.append({"date": date, "temperature_max_c": _value(daily, "temperature_2m_max", index),
                       "temperature_min_c": _value(daily, "temperature_2m_min", index),
                       "rainfall_mm": _value(daily, "precipitation_sum", index),
                       "wind_max_kmh": _value(daily, "wind_speed_10m_max", index),
                       "wind_gust_max_kmh": _value(daily, "wind_gusts_10m_max", index),
                       "solar_estimate_kwh": solar_day["estimated_energy_kwh"] if solar_day else 0,
                       "peak_sun_hours": solar_day["peak_sun_hours"] if solar_day else 0})
    return {"source": "Open-Meteo", "is_forecast": True, "latitude": lat, "longitude": lon,
            "panel_watts": panel_watts, "days": result}


FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value):
    """Neutralise spreadsheet formula injection: text cells starting with = + - @ TAB CR get a ' prefix.

    Numbers are written as-is (a negative temperature is data, not a formula)."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value
