"""Weather & solar HTTP API (signed-in users only).

Endpoints that call outside providers are `async` and release the request's database connection
before awaiting the provider (see `UpstreamUser`), so slow providers can't exhaust the DB pool.
Endpoints that only touch the database are plain `def` (FastAPI runs them in its threadpool).
"""

import csv
import io
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status

from app.core.config import settings
from app.core.exceptions import NotFound
from app.core.rate_limit import limiter
from app.modules.accounts.deps import AuthUser, DbSession
from app.modules.accounts.services.session_service import CurrentUser
from app.modules.weather.schemas import LocationCreate, LocationOut, SimulationConfig
from app.modules.weather.services import forecast as fc
from app.modules.weather.services import gdacs, geocoding, hazards, imd, locations, simulation

router = APIRouter(prefix="/api/v1/weather", tags=["weather"])


# ---------------------------------------------------------------- auth + rate-limit dependencies

def _weather_user(user: AuthUser) -> CurrentUser:
    limiter.hit(f"wx:{user.id}", limit=120, window_seconds=60)  # one budget across all weather endpoints
    return user


WeatherUser = Annotated[CurrentUser, Depends(_weather_user)]


def _upstream_user(user: WeatherUser, db: DbSession) -> CurrentUser:
    db.close()  # return the pooled connection before slow outside I/O
    return user


UpstreamUser = Annotated[CurrentUser, Depends(_upstream_user)]


def _search_user(user: UpstreamUser) -> CurrentUser:
    limiter.hit(f"wx-search:{user.id}", limit=30, window_seconds=60)
    return user


def _reverse_user(user: UpstreamUser) -> CurrentUser:
    limiter.hit(f"wx-reverse:{user.id}", limit=20, window_seconds=60)
    return user


def _export_user(user: UpstreamUser) -> CurrentUser:
    limiter.hit(f"wx-export:{user.id}", limit=10, window_seconds=60)
    return user


def _location_writer(user: WeatherUser) -> CurrentUser:
    limiter.hit(f"wx-locw:{user.id}", limit=60, window_seconds=3600)
    return user


SearchUser = Annotated[CurrentUser, Depends(_search_user)]
ReverseUser = Annotated[CurrentUser, Depends(_reverse_user)]
ExportUser = Annotated[CurrentUser, Depends(_export_user)]
LocationWriter = Annotated[CurrentUser, Depends(_location_writer)]

Lat = Annotated[float, Query(ge=-90, le=90)]
Lon = Annotated[float, Query(ge=-180, le=180)]
PanelWatts = Annotated[float, Query(gt=0, le=100000)]
DEFAULT_LAT, DEFAULT_LON = settings.weather_default_latitude, settings.weather_default_longitude


# ---------------------------------------------------------------- weather

@router.get("/forecast")
async def forecast(user: UpstreamUser, lat: Lat = DEFAULT_LAT, lon: Lon = DEFAULT_LON,
                   days: Annotated[int, Query(ge=1, le=7)] = 7):
    data = await fc.get_forecast(lat, lon, days)
    return {"source": "Open-Meteo", "latitude": lat, "longitude": lon, "data": data}


@router.get("/current")
async def current(user: UpstreamUser, lat: Lat = DEFAULT_LAT, lon: Lon = DEFAULT_LON):
    data = await fc.get_forecast(lat, lon, 1)
    return {"source": "Open-Meteo", "latitude": lat, "longitude": lon,
            "current": data.get("current", {}), "timezone": data.get("timezone")}


# ---------------------------------------------------------------- solar

@router.get("/solar/forecast")
async def solar_forecast(user: UpstreamUser, lat: Lat = DEFAULT_LAT, lon: Lon = DEFAULT_LON,
                         panel_watts: PanelWatts = 100):
    weather = await fc.get_forecast(lat, lon, 7)
    return fc.calculate_solar_forecast(weather, panel_watts, settings.solar_system_efficiency)


@router.get("/solar/summary")
async def solar_summary(user: UpstreamUser, lat: Lat = DEFAULT_LAT, lon: Lon = DEFAULT_LON,
                        panel_watts: PanelWatts = 100):
    result = fc.calculate_solar_forecast(await fc.get_forecast(lat, lon, 7), panel_watts,
                                         settings.solar_system_efficiency)
    return {"is_forecast": True, "today": result["daily"][0] if result["daily"] else None,
            "seven_day_estimate_kwh": round(sum(d["estimated_energy_kwh"] for d in result["daily"]), 3),
            "panel_watts": panel_watts, "system_efficiency": settings.solar_system_efficiency}


# ---------------------------------------------------------------- alerts & hazards

@router.get("/alerts/cyclone")
async def cyclone_alerts(user: UpstreamUser, lat: Lat = DEFAULT_LAT, lon: Lon = DEFAULT_LON):
    return await gdacs.cyclone_overview(lat, lon)


@router.get("/hazards")
async def get_hazards(user: UpstreamUser, lat: Lat = DEFAULT_LAT, lon: Lon = DEFAULT_LON,
                      radius_km: Annotated[float, Query(ge=1, le=20000)] = 300):
    return await hazards.hazard_overview(lat, lon, radius_km)


# ---------------------------------------------------------------- IMD feeds

@router.get("/imd/feeds")
async def list_imd_feeds(user: UpstreamUser):
    return imd.feed_catalogue()


@router.get("/imd/feeds/{feed}")
async def read_imd_feed(user: UpstreamUser, feed: Annotated[str, Path(max_length=64)],
                        identifier: Annotated[str | None, Query(max_length=100)] = None,
                        station_id: Annotated[str | None, Query(max_length=20)] = None,
                        lat: Lat = DEFAULT_LAT, lon: Lon = DEFAULT_LON):
    if feed not in imd.IMD_FEEDS:
        raise NotFound("This feed is not in the documented IMD API allowlist.", code="unknown_feed")
    return await imd.get_imd_feed(feed, identifier, station_id, lat, lon)


# ---------------------------------------------------------------- virtual IoT (simulated)

@router.get("/iot/simulated")
def simulated(user: WeatherUser, db: DbSession,
              panel_watts: Annotated[float | None, Query(gt=0, le=100000)] = None,
              battery_wh: Annotated[float | None, Query(gt=0, le=1000000)] = None):
    config, _ = simulation.get_config(db, user.id)
    db.close()
    return simulation.simulated_iot(panel_watts if panel_watts is not None else config["panel_watts"],
                                    battery_wh if battery_wh is not None else config["battery_capacity_wh"],
                                    config["efficiency"], config["daily_consumption_wh"])


@router.get("/iot/simulation/config")
def get_simulation_config(user: WeatherUser, db: DbSession):
    config, custom = simulation.get_config(db, user.id)
    return {"status": "custom" if custom else "default", "is_simulated": True, "config": config}


@router.post("/iot/simulation/config")
def set_simulation_config(payload: SimulationConfig, user: LocationWriter, db: DbSession):
    return {"status": "updated", "is_simulated": True, "config": simulation.save_config(db, user.id, payload)}


# ---------------------------------------------------------------- locations

@router.get("/locations/search")
async def location_search(user: SearchUser, q: Annotated[str, Query(min_length=2, max_length=120)]):
    query = geocoding.normalize_query(q)
    return {"query": query, "source": "Open-Meteo Geocoding", "results": await geocoding.search_locations(query)}


@router.get("/locations/reverse")
async def location_reverse(user: ReverseUser, lat: Annotated[float, Query(ge=-90, le=90)],
                           lon: Annotated[float, Query(ge=-180, le=180)]):
    return await geocoding.reverse_geocode(lat, lon)


@router.get("/locations", response_model=list[LocationOut])
def list_locations(user: WeatherUser, db: DbSession):
    return locations.list_locations(db, user.id)


@router.post("/locations", response_model=LocationOut, status_code=status.HTTP_201_CREATED)
def create_location(payload: LocationCreate, user: LocationWriter, db: DbSession):
    return locations.create_location(db, user.id, payload)


LocationId = Annotated[int, Path(ge=1, le=2**63 - 1)]


@router.put("/locations/{location_id}", response_model=LocationOut)
def update_location(location_id: LocationId, payload: LocationCreate, user: LocationWriter, db: DbSession):
    return locations.update_location(db, user.id, location_id, payload)


@router.post("/locations/{location_id}/default", response_model=LocationOut)
def set_default_location(location_id: LocationId, user: LocationWriter, db: DbSession):
    return locations.set_default(db, user.id, location_id)


@router.delete("/locations/{location_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_location(location_id: LocationId, user: LocationWriter, db: DbSession) -> Response:
    locations.delete_location(db, user.id, location_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- reports

@router.get("/reports/daily")
async def report_daily(user: UpstreamUser, lat: Lat = DEFAULT_LAT, lon: Lon = DEFAULT_LON,
                       panel_watts: PanelWatts = 100):
    return {**await fc.report(1, lat, lon, panel_watts), "report_type": "daily"}


@router.get("/reports/weekly")
async def report_weekly(user: UpstreamUser, lat: Lat = DEFAULT_LAT, lon: Lon = DEFAULT_LON,
                        panel_watts: PanelWatts = 100):
    return {**await fc.report(7, lat, lon, panel_watts), "report_type": "weekly"}


@router.get("/reports/monthly")
async def report_monthly(user: UpstreamUser, lat: Lat = DEFAULT_LAT, lon: Lon = DEFAULT_LON,
                         panel_watts: PanelWatts = 100):
    data = await fc.report(7, lat, lon, panel_watts)
    total = sum(day["solar_estimate_kwh"] or 0 for day in data["days"])
    return {**data, "report_type": "monthly_estimate",
            "monthly_estimate_kwh": round(total * 30 / max(1, len(data["days"])), 3),
            "method": "Extrapolated from the available seven-day forecast; not a month-ahead weather forecast."}


@router.get("/reports/export")
async def export_csv(user: ExportUser, lat: Lat = DEFAULT_LAT, lon: Lon = DEFAULT_LON,
                     panel_watts: PanelWatts = 100, days: Annotated[int, Query(ge=1, le=7)] = 7) -> Response:
    data = await fc.report(days, lat, lon, panel_watts)
    buffer = io.StringIO()
    fields = list(data["days"][0].keys()) if data["days"] else ["date"]
    writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows({k: fc.csv_safe(v) for k, v in row.items()} for row in data["days"])
    return Response(buffer.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="renewable-weather-report.csv"'})
