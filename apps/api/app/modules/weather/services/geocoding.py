"""Place search (Open-Meteo geocoding) and reverse geocoding (OpenStreetMap Nominatim), heavily cached.

Nominatim's usage policy allows at most 1 request/second and forbids heavy use, so reverse lookups are
cached for 7 days on a ~1 km grid and throttled globally per process.
"""

import asyncio
import hashlib
import time
import unicodedata

from app.core.cache import cache
from app.core.config import settings
from app.core.exceptions import InvalidInput, ServiceUnavailable
from app.modules.weather import http
from app.modules.weather.http import UpstreamError
from app.modules.weather.services import coord_key, round_coord

SEARCH_TTL = 24 * 3600
SEARCH_STALE = 7 * 24 * 3600
REVERSE_TTL = 7 * 24 * 3600
REVERSE_STALE = 30 * 24 * 3600

QUERY_MIN, QUERY_MAX = 2, 120
NOMINATIM_INTERVAL = 1.0      # seconds between requests (Nominatim policy)
NOMINATIM_MAX_WAITERS = 20    # beyond this, fail fast instead of queueing for minutes

_reverse_lock: asyncio.Lock | None = None
_last_reverse_request = 0.0
_reverse_waiters = 0


def normalize_query(q: str) -> str:
    """Drop control/format characters, collapse whitespace, case-fold. Raises 422 if too short/long."""
    cleaned = "".join(ch for ch in q if unicodedata.category(ch)[0] != "C" or ch in " \t")
    cleaned = " ".join(cleaned.split()).casefold()
    if not QUERY_MIN <= len(cleaned) <= QUERY_MAX:
        raise InvalidInput(f"Search text must be {QUERY_MIN}–{QUERY_MAX} characters.", code="invalid_query")
    return cleaned


def _normalize_results(payload: dict) -> list[dict]:
    rows = payload.get("results") or []
    return [{
        "name": row.get("name"), "latitude": row.get("latitude"), "longitude": row.get("longitude"),
        "country": row.get("country"), "country_code": row.get("country_code"),
        "admin1": row.get("admin1"), "admin2": row.get("admin2"),
        "timezone": row.get("timezone"), "feature_code": row.get("feature_code"),
    } for row in rows[:8] if isinstance(row, dict)]


async def search_locations(query: str) -> list[dict]:
    """`query` must already be normalized. Raises 503 when nothing can be served."""
    async def load() -> list[dict]:
        payload = await http.get_json(settings.open_meteo_geocoding_url, params={
            "name": query, "count": 8, "language": "en", "format": "json"})
        if not isinstance(payload, dict):
            raise UpstreamError("invalid_json")
        return _normalize_results(payload)

    key = "wx:geo:" + hashlib.sha256(query.encode()).hexdigest()[:32]
    try:
        return await cache.get_or_load(key, load, ttl=SEARCH_TTL, stale_seconds=SEARCH_STALE)
    except UpstreamError:
        raise ServiceUnavailable("Location search is temporarily unavailable. Please try again shortly.",
                                 code="geocoding_unavailable", headers={"Retry-After": "30"}) from None


async def _throttled_reverse(lat: float, lon: float) -> dict:
    global _reverse_lock, _last_reverse_request, _reverse_waiters
    if _reverse_lock is None:
        _reverse_lock = asyncio.Lock()
    if _reverse_waiters >= NOMINATIM_MAX_WAITERS:
        raise UpstreamError("busy")
    _reverse_waiters += 1
    try:
        async with _reverse_lock:
            delay = NOMINATIM_INTERVAL - (time.monotonic() - _last_reverse_request)
            if delay > 0:
                await asyncio.sleep(delay)
            try:
                payload = await http.get_json(settings.open_street_map_reverse_url, params={
                    "lat": f"{lat:.2f}", "lon": f"{lon:.2f}", "format": "jsonv2", "zoom": 10, "addressdetails": 1,
                }, headers={"User-Agent": f"ForYouPlatform/1.0 (weather module reverse geocoding; "
                                          f"+{settings.public_origin})"})
            finally:
                _last_reverse_request = time.monotonic()
    finally:
        _reverse_waiters -= 1
    if not isinstance(payload, dict):
        raise UpstreamError("invalid_json")
    address = payload.get("address") if isinstance(payload.get("address"), dict) else {}
    locality = next((address.get(k) for k in ("village", "hamlet", "town", "city", "municipality", "suburb")
                     if address.get(k)), None)
    district = address.get("county") or address.get("state_district")
    parts = [p for p in (locality, district, address.get("state"), address.get("country")) if p]
    return {"name": ", ".join(dict.fromkeys(parts)) or payload.get("display_name") or "Current location",
            "display_name": payload.get("display_name")}


async def reverse_geocode(latitude: float, longitude: float) -> dict:
    rlat, rlon = round_coord(latitude), round_coord(longitude)
    try:
        place = await cache.get_or_load(f"wx:reverse:{coord_key(latitude, longitude)}",
                                        lambda: _throttled_reverse(rlat, rlon),
                                        ttl=REVERSE_TTL, stale_seconds=REVERSE_STALE)
    except UpstreamError:
        raise ServiceUnavailable("Could not look up the place name for this position right now.",
                                 code="geocoding_unavailable", headers={"Retry-After": "30"}) from None
    return {"name": place["name"], "display_name": place["display_name"], "latitude": latitude,
            "longitude": longitude, "source": "OpenStreetMap Nominatim"}
