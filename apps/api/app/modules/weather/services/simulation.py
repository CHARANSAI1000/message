"""Simulated (software-only) solar/battery telemetry and each user's simulation settings."""

import math
import uuid
from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.modules.weather.models import WeatherSettings
from app.modules.weather.schemas import SimulationConfig

DEFAULT_CONFIG = {"panel_watts": 100.0, "battery_capacity_wh": 420.0, "efficiency": 0.75,
                  "daily_consumption_wh": 500.0}


def get_config(db: Session, user_id: uuid.UUID) -> tuple[dict, bool]:
    """(config, is_custom). Config keys match the original API: panel_watts, battery_capacity_wh,
    efficiency, daily_consumption_wh."""
    row = db.get(WeatherSettings, user_id)
    if row is None:
        return {**DEFAULT_CONFIG, "efficiency": settings.solar_system_efficiency}, False
    return {"panel_watts": row.panel_watts, "battery_capacity_wh": row.battery_capacity_wh,
            "efficiency": row.system_efficiency, "daily_consumption_wh": row.daily_consumption_wh}, True


def save_config(db: Session, user_id: uuid.UUID, payload: SimulationConfig) -> dict:
    values = payload.model_dump()
    db.execute(insert(WeatherSettings).values(user_id=user_id, **values).on_conflict_do_update(
        index_elements=[WeatherSettings.user_id], set_={**values, "updated_at": func.now()}))
    db.commit()
    return {"panel_watts": payload.panel_watts, "battery_capacity_wh": payload.battery_capacity_wh,
            "efficiency": payload.system_efficiency, "daily_consumption_wh": payload.daily_consumption_wh}


def simulated_iot(panel_watts: float, battery_wh: float, efficiency: float = 0.75,
                  daily_consumption_wh: float = 500) -> dict:
    now = datetime.now(timezone.utc)
    # Repeatable daily daylight curve; purely synthetic telemetry.
    hour = now.hour + now.minute / 60
    daylight = max(0.0, math.sin(math.pi * (hour - 6) / 12)) if 6 <= hour <= 18 else 0.0
    estimated_power = panel_watts * daylight * efficiency
    soc = min(95.0, max(25.0, 65 + 20 * math.sin((hour - 8) * math.pi / 12)))
    return {
        "recorded_at": now.isoformat(),
        "is_simulated": True,
        "panel": {"rated_watts": panel_watts, "estimated_power_w": round(estimated_power, 2)},
        "battery": {"capacity_wh": battery_wh, "state_of_charge_pct": round(soc, 1),
                    "estimated_energy_wh": round(battery_wh * soc / 100, 1),
                    "voltage_v": round(11.8 + (soc / 100) * 1.0, 2)},
        "daily_consumption_wh": daily_consumption_wh,
        "state": "charging" if daylight > 0 and estimated_power > 5 else "discharging",
        "note": "SIMULATED software demonstration data. No physical equipment is connected.",
    }
