"""Saved weather locations. Every query is scoped to the owner: other users' rows are simply "not found"."""

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import Conflict, NotFound
from app.modules.accounts.models.user import User
from app.modules.weather.models import MAX_LOCATIONS_PER_USER, WeatherLocation
from app.modules.weather.schemas import LocationCreate


def _ordered(db: Session, user_id: uuid.UUID) -> list[WeatherLocation]:
    return list(db.scalars(select(WeatherLocation).where(WeatherLocation.user_id == user_id)
                           .order_by(WeatherLocation.is_default.desc(), WeatherLocation.name, WeatherLocation.id)))


def list_locations(db: Session, user_id: uuid.UUID) -> list[WeatherLocation]:
    rows = _ordered(db, user_id)
    if rows:
        return rows
    # First visit: create the default place. Concurrent first requests both try; the partial unique
    # index (one default per user) lets exactly one insert win and the other do nothing.
    db.execute(insert(WeatherLocation).values(
        user_id=user_id, name=settings.weather_default_location_name,
        latitude=settings.weather_default_latitude, longitude=settings.weather_default_longitude, is_default=True,
    ).on_conflict_do_nothing(index_elements=[WeatherLocation.user_id], index_where=WeatherLocation.is_default))
    db.commit()
    return _ordered(db, user_id)


def _lock_user(db: Session, user_id: uuid.UUID) -> None:
    """Serialise this user's location writes (cap check + default switch) across requests/instances."""
    db.execute(select(User.id).where(User.id == user_id).with_for_update())


def _get_owned(db: Session, user_id: uuid.UUID, location_id: int) -> WeatherLocation:
    row = db.scalar(select(WeatherLocation).where(WeatherLocation.id == location_id,
                                                  WeatherLocation.user_id == user_id))
    if row is None:
        raise NotFound("Location not found", code="location_not_found")
    return row


def _clear_default(db: Session, user_id: uuid.UUID, except_id: int | None = None) -> None:
    stmt = update(WeatherLocation).where(WeatherLocation.user_id == user_id, WeatherLocation.is_default)
    if except_id is not None:
        stmt = stmt.where(WeatherLocation.id != except_id)
    db.execute(stmt.values(is_default=False))


def create_location(db: Session, user_id: uuid.UUID, payload: LocationCreate) -> WeatherLocation:
    _lock_user(db, user_id)
    count = db.scalar(select(func.count()).select_from(WeatherLocation).where(WeatherLocation.user_id == user_id))
    if count >= MAX_LOCATIONS_PER_USER:
        db.rollback()
        raise Conflict(f"You can save at most {MAX_LOCATIONS_PER_USER} locations.", code="location_limit")
    if payload.is_default:
        _clear_default(db, user_id)
    row = WeatherLocation(user_id=user_id, **payload.model_dump())
    db.add(row)
    db.commit()
    return row


def update_location(db: Session, user_id: uuid.UUID, location_id: int, payload: LocationCreate) -> WeatherLocation:
    _lock_user(db, user_id)
    row = _get_owned(db, user_id, location_id)
    if payload.is_default:
        _clear_default(db, user_id, except_id=row.id)
        db.flush()
    for key, value in payload.model_dump().items():
        setattr(row, key, value)
    db.commit()
    return row


def set_default(db: Session, user_id: uuid.UUID, location_id: int) -> WeatherLocation:
    _lock_user(db, user_id)
    row = _get_owned(db, user_id, location_id)
    _clear_default(db, user_id, except_id=row.id)
    db.flush()
    row.is_default = True
    db.commit()
    return row


def delete_location(db: Session, user_id: uuid.UUID, location_id: int) -> None:
    _lock_user(db, user_id)
    row = _get_owned(db, user_id, location_id)
    was_default = row.is_default
    db.delete(row)
    db.flush()
    if was_default:
        replacement = db.scalar(select(WeatherLocation).where(WeatherLocation.user_id == user_id)
                                .order_by(WeatherLocation.name, WeatherLocation.id).limit(1))
        if replacement is not None:
            replacement.is_default = True
    db.commit()
