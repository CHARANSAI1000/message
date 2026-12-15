"""Weather module tables: saved places and per-user solar/IoT simulation settings.

Forecasts, alerts and simulated readings are not stored: they are served from the shared cache.
"""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Identity, Index, Text, false, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.encrypted_types import EncryptedFloat, EncryptedText
from app.core.orm import Base

MAX_LOCATIONS_PER_USER = 50


class WeatherLocation(Base):
    """A place a user watches. At most one default per user (partial unique index)."""

    __tablename__ = "weather_locations"
    __table_args__ = (
        Index("uq_weather_locations_one_default", "user_id", unique=True, postgresql_where=text("is_default")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # Saved places reveal where people live and work: encrypted at rest (ranges validated by the API schema).
    name: Mapped[str] = mapped_column(EncryptedText("weather_locations.name"))
    latitude: Mapped[float] = mapped_column(EncryptedFloat("weather_locations.latitude"))
    longitude: Mapped[float] = mapped_column(EncryptedFloat("weather_locations.longitude"))
    is_default: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class WeatherSettings(Base):
    """Solar panel / battery parameters for the simulated IoT feed (one row per user)."""

    __tablename__ = "weather_settings"
    __table_args__ = (
        CheckConstraint("panel_watts > 0 AND panel_watts <= 100000", name="panel_watts_range"),
        CheckConstraint("battery_capacity_wh > 0 AND battery_capacity_wh <= 1000000", name="battery_range"),
        CheckConstraint("system_efficiency > 0 AND system_efficiency <= 1", name="efficiency_range"),
        CheckConstraint("daily_consumption_wh >= 0 AND daily_consumption_wh <= 1000000", name="consumption_range"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    panel_watts: Mapped[float]
    battery_capacity_wh: Mapped[float]
    system_efficiency: Mapped[float]
    daily_consumption_wh: Mapped[float]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
