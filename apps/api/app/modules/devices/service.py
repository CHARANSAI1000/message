"""Find My Device business logic.

Trust model
- Only the account owner (any of their signed-in sessions) can see or command their devices; every
  query is scoped by user_id and a device that isn't yours is "not found".
- A device reports only for itself, identified by the session cookie it signed in with.
- Locations are encrypted at rest (crypto.py) and only the newest `device_location_history` points
  (max `device_location_retention_days` old) are kept.
- Erasing needs fresh proof (password or emailed code), revokes the device's session immediately,
  and every remote action leaves an audit row and a notice on the owner's other devices.
"""

import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import Conflict, Forbidden, InvalidInput, NotFound
from app.core.realtime import hub
from app.core.security import verify_password
from app.modules.accounts.models.auth_session import AuthSession
from app.modules.accounts.models.user import User
from app.modules.devices import crypto
from app.modules.devices.models import Device, DeviceCommand, DeviceLocation
from app.modules.devices.schemas import (
    CommandOut, DeviceDetailOut, DeviceOut, DeviceSelfIn, HeartbeatIn, LocationIn, LocationOut, PendingCommand,
    SelfStateOut,
)
from app.modules.notifications.services import fcm_service, push_service
from app.modules.accounts.services import otp_service
from app.modules.accounts.services.session_service import CurrentUser

log = logging.getLogger(__name__)

ONLINE_WINDOW = timedelta(minutes=3)
SEEN_WRITE_INTERVAL = timedelta(seconds=30)  # throttle last_seen writes from heartbeats
MAX_DEVICES_PER_USER = 30
MAX_CLOCK_SKEW = timedelta(minutes=2)
MAX_REPORT_AGE = timedelta(days=7)
COMMAND_AUDIT_DAYS = 90
SIGNED_OUT_DEVICE_DAYS = 180


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _install_hash(install_id: str) -> bytes:
    return hashlib.sha256(install_id.encode()).digest()


# ---------------------------------------------------------------- lookups
def _own_device(db: Session, user_id: uuid.UUID, device_id: uuid.UUID, *, lock: bool = False) -> Device:
    stmt = select(Device).where(Device.id == device_id, Device.user_id == user_id)
    device = db.scalar(stmt.with_for_update() if lock else stmt)
    if device is None:
        raise NotFound("Device not found")
    return device


def _self_device(db: Session, user: CurrentUser) -> Device:
    device = db.scalar(select(Device).where(Device.session_id == user.session_id, Device.user_id == user.id))
    if device is None:
        raise NotFound("This device isn't set up for Find My Device yet", code="device_not_registered")
    return device


def _point_out(point: dict, source: str, recorded_at: datetime) -> LocationOut:
    return LocationOut(
        latitude=point["lat"], longitude=point["lon"], accuracy_m=point["acc"], altitude_m=point.get("alt"),
        speed_mps=point.get("spd"), heading_deg=point.get("hdg"), source=source, recorded_at=recorded_at,
    )


def _decrypt_row(row: DeviceLocation) -> LocationOut | None:
    point = crypto.decrypt(row.device_id, row.nonce, row.ciphertext)
    return _point_out(point, row.source, row.recorded_at) if point else None


def _device_out(device: Device, user: CurrentUser, location: LocationOut | None) -> DeviceOut:
    now = _now()
    return DeviceOut(
        id=device.id, name=device.name, platform=device.platform, model=device.model,
        find_enabled=device.find_enabled, signed_in=device.session_id is not None,
        online=bool(device.session_id and device.last_seen_at and now - device.last_seen_at < ONLINE_WINDOW),
        current=device.session_id == user.session_id, can_wake=bool(device.fcm_token and device.session_id),
        lost_mode=device.lost_mode, lost_message=device.lost_message, lost_contact=device.lost_contact,
        lost_since=device.lost_since, battery_pct=device.battery_pct, charging=device.charging,
        last_seen_at=device.last_seen_at, wipe_requested_at=device.wipe_requested_at,
        wipe_completed_at=device.wipe_completed_at, created_at=device.created_at, location=location,
    )


def _pending(db: Session, device: Device, *, mark_delivered: bool) -> list[PendingCommand]:
    now = _now()
    rows = list(db.scalars(
        select(DeviceCommand)
        .where(DeviceCommand.device_id == device.id, DeviceCommand.status == "pending", DeviceCommand.expires_at > now)
        .order_by(DeviceCommand.created_at)
    ))
    if mark_delivered and rows:
        db.execute(update(DeviceCommand).where(DeviceCommand.id.in_([r.id for r in rows]))
                   .values(status="delivered", delivered_at=now))
    return [PendingCommand(id=r.id, kind=r.kind, params=r.params or {}) for r in rows]


def _self_state(db: Session, device: Device) -> SelfStateOut:
    commands = _pending(db, device, mark_delivered=True) if device.find_enabled else []
    db.commit()
    return SelfStateOut(device_id=device.id, find_enabled=device.find_enabled, lost_mode=device.lost_mode,
                        lost_message=device.lost_message, lost_contact=device.lost_contact, commands=commands)


# ---------------------------------------------------------------- the device itself
def register_self(db: Session, user: CurrentUser, body: DeviceSelfIn) -> SelfStateOut:
    """Create or update this device (keyed by its install id) and link it to the current session."""
    install = _install_hash(body.install_id)
    count = db.scalar(select(func.count()).select_from(Device).where(Device.user_id == user.id)) or 0
    existing = db.scalar(select(Device).where(Device.user_id == user.id, Device.install_id == install))
    if existing is None and count >= MAX_DEVICES_PER_USER:
        raise Conflict("Too many devices on this account. Remove old ones in Find My Device first.",
                       code="too_many_devices")
    # This session may have been linked to another install id before (rare): unlink it first.
    db.execute(update(Device).where(Device.session_id == user.session_id, Device.install_id != install)
               .values(session_id=None))
    if body.fcm_token:  # a push token belongs to one install only
        db.execute(update(Device).where(Device.fcm_token == body.fcm_token, Device.install_id != install)
                   .values(fcm_token=None))
    values = dict(
        session_id=user.session_id, name=body.name, platform=body.platform, model=body.model,
        app_version=body.app_version, find_enabled=body.find_enabled, last_seen_at=_now(),
    )
    if body.fcm_token:
        values["fcm_token"] = body.fcm_token
    device = db.scalar(
        insert(Device).values(id=uuid.uuid4(), user_id=user.id, install_id=install, **values)
        .on_conflict_do_update(constraint="uq_devices_user_install", set_={
            **values,
            # Signing in again after an erase starts fresh.
            "wipe_requested_at": None, "wipe_completed_at": None, "wipe_token_hash": None,
        })
        .returning(Device)
        .execution_options(populate_existing=True)
    )
    if not body.find_enabled:
        _forget_locations(db, device)
    return _self_state(db, device)


def get_self(db: Session, user: CurrentUser) -> SelfStateOut:
    return _self_state(db, _self_device(db, user))


def set_find_enabled(db: Session, user: CurrentUser, enabled: bool) -> SelfStateOut:
    """Consent switch, only changeable on the device itself (so a thief's account access can't enable it…
    and an owner's lost phone can't be switched off remotely by someone else)."""
    device = _self_device(db, user)
    device.find_enabled = enabled
    if not enabled:
        _forget_locations(db, device)
        db.execute(update(DeviceCommand).where(DeviceCommand.device_id == device.id,
                                               DeviceCommand.status.in_(("pending", "delivered")))
                   .values(status="failed", detail="Find My Device was turned off on the device"))
    return _self_state(db, device)


def heartbeat(db: Session, user: CurrentUser, body: HeartbeatIn) -> SelfStateOut:
    device = _self_device(db, user)
    now = _now()
    changed = (body.battery_pct is not None and body.battery_pct != device.battery_pct) or (
        body.charging is not None and body.charging != device.charging)
    if changed or device.last_seen_at is None or now - device.last_seen_at > SEEN_WRITE_INTERVAL:
        device.last_seen_at = now
        if body.battery_pct is not None:
            device.battery_pct = body.battery_pct
        if body.charging is not None:
            device.charging = body.charging
    return _self_state(db, device)


def report_location(db: Session, user: CurrentUser, body: LocationIn) -> None:
    device = _self_device(db, user)
    if not device.find_enabled:
        raise Forbidden("Find My Device is turned off on this device", code="find_disabled")
    now = _now()
    if body.recorded_at > now + MAX_CLOCK_SKEW or body.recorded_at < now - MAX_REPORT_AGE:
        raise InvalidInput("Location time is out of range", code="bad_time")

    point = {"lat": round(body.latitude, 6), "lon": round(body.longitude, 6), "acc": round(body.accuracy_m, 1)}
    for key, value in (("alt", body.altitude_m), ("spd", body.speed_mps), ("hdg", body.heading_deg)):
        if value is not None:
            point[key] = round(value, 1)
    nonce, ciphertext = crypto.encrypt(device.id, point)
    db.add(DeviceLocation(device_id=device.id, source=body.source, nonce=nonce, ciphertext=ciphertext,
                          recorded_at=body.recorded_at))
    device.last_seen_at = now
    if device.last_location_at is None or body.recorded_at > device.last_location_at:
        device.last_location_at = body.recorded_at
    if body.battery_pct is not None:
        device.battery_pct = body.battery_pct
    if body.charging is not None:
        device.charging = body.charging
    if body.command_id is not None:
        db.execute(update(DeviceCommand)
                   .where(DeviceCommand.id == body.command_id, DeviceCommand.device_id == device.id,
                          DeviceCommand.kind == "locate", DeviceCommand.status.in_(("pending", "delivered")))
                   .values(status="completed", completed_at=now))
    db.flush()
    _trim_history(db, device.id)
    db.commit()

    hub.notify([user.id], {"type": "device_update", "device_id": str(device.id)})
    if device.lost_mode:
        _notice(user.id, "Your lost device checked in", f"{device.name} reported its location. Open Find My Device to see it.",
                tag=f"device-{device.id}")


def ack(db: Session, user: CurrentUser, command_id: uuid.UUID, status: str, detail: str) -> None:
    device = _self_device(db, user)
    result = db.execute(
        update(DeviceCommand)
        .where(DeviceCommand.id == command_id, DeviceCommand.device_id == device.id,
               DeviceCommand.status.in_(("pending", "delivered")))
        .values(status=status, detail=detail, completed_at=_now())
    )
    if result.rowcount == 0:
        raise NotFound("Command not found")
    db.commit()
    hub.notify([user.id], {"type": "device_update", "device_id": str(device.id)})


def unlock_lost_mode(db: Session, user: CurrentUser, password: str | None, code: str | None) -> SelfStateOut:
    """The owner got the device back: leave lost mode on the device itself, after proving who they are."""
    device = _self_device(db, user)
    _step_up(db, user, password, code)
    _clear_lost(device)
    db.commit()
    hub.notify([user.id], {"type": "device_update", "device_id": str(device.id)})
    return _self_state(db, device)


# ---------------------------------------------------------------- the owner
def list_devices(db: Session, user: CurrentUser) -> list[DeviceOut]:
    devices = list(db.scalars(
        select(Device).where(Device.user_id == user.id)
        .order_by(Device.last_seen_at.desc().nulls_last(), Device.created_at.desc())
    ))
    if not devices:
        return []
    latest = {
        row.device_id: row for row in db.scalars(
            select(DeviceLocation)
            .where(DeviceLocation.device_id.in_([d.id for d in devices]))
            .distinct(DeviceLocation.device_id)
            .order_by(DeviceLocation.device_id, DeviceLocation.recorded_at.desc())
        )
    }
    return [_device_out(d, user, _decrypt_row(latest[d.id]) if d.id in latest else None) for d in devices]


def device_detail(db: Session, user: CurrentUser, device_id: uuid.UUID) -> DeviceDetailOut:
    device = _own_device(db, user.id, device_id)
    rows = list(db.scalars(
        select(DeviceLocation).where(DeviceLocation.device_id == device.id)
        .order_by(DeviceLocation.recorded_at.desc()).limit(settings.device_location_history)
    ))
    history = [p for p in (_decrypt_row(r) for r in rows) if p is not None]
    commands = list(db.scalars(
        select(DeviceCommand).where(DeviceCommand.device_id == device.id)
        .order_by(DeviceCommand.created_at.desc()).limit(20)
    ))
    base = _device_out(device, user, history[0] if history else None)
    return DeviceDetailOut(
        **base.model_dump(), history=history,
        commands=[CommandOut(id=c.id, kind=c.kind, status=c.status, detail=c.detail, requested_from=c.requested_from,
                             created_at=c.created_at, completed_at=c.completed_at) for c in commands],
    )


def rename(db: Session, user: CurrentUser, device_id: uuid.UUID, name: str) -> DeviceOut:
    device = _own_device(db, user.id, device_id)
    device.name = name
    db.commit()
    return _device_out(device, user, None)


def remove(db: Session, user: CurrentUser, device_id: uuid.UUID) -> None:
    """Forget a device. If it is still signed in, that sign-in ends too."""
    device = _own_device(db, user.id, device_id)
    if device.session_id == user.session_id:
        raise InvalidInput("This is the device you're using. Sign out instead.", code="current_device")
    session_id = device.session_id
    db.delete(device)
    if session_id:
        db.execute(delete(AuthSession).where(AuthSession.id == session_id, AuthSession.user_id == user.id))
    db.commit()
    if session_id:
        hub.disconnect_session(session_id)


def issue(db: Session, user: CurrentUser, device_id: uuid.UUID, kind: str, params: dict, requested_from: str) -> CommandOut:
    """Queue locate / ring / stop_ring for a device and wake it (WebSocket if open, else a push)."""
    device = _own_device(db, user.id, device_id, lock=True)
    _check_commandable(device, user)
    now = _now()
    # A newer request replaces older undelivered ones of the same kind.
    db.execute(update(DeviceCommand)
               .where(DeviceCommand.device_id == device.id, DeviceCommand.kind == kind,
                      DeviceCommand.status == "pending")
               .values(status="expired", detail="Replaced by a newer request"))
    if kind == "stop_ring":
        db.execute(update(DeviceCommand)
                   .where(DeviceCommand.device_id == device.id, DeviceCommand.kind == "ring",
                          DeviceCommand.status == "pending")
                   .values(status="expired", detail="Stopped"))
    command = DeviceCommand(
        device_id=device.id, user_id=user.id, kind=kind, params=params, requested_by_session=user.session_id,
        requested_from=requested_from[:120], expires_at=now + timedelta(seconds=settings.device_command_ttl_seconds),
        created_at=now,
    )
    db.add(command)
    db.commit()
    _wake(device, user.id, command)
    if kind in ("locate", "ring"):
        verb = "located" if kind == "locate" else "made to ring"
        _notice(user.id, "Find My Device", f"{device.name} is being {verb} from {requested_from or 'another device'}.",
                tag=f"device-{device.id}")
    return _command_out(command)


def set_lost_mode(db: Session, user: CurrentUser, device_id: uuid.UUID, enabled: bool, message: str,
                  contact: str, requested_from: str) -> DeviceOut:
    device = _own_device(db, user.id, device_id, lock=True)
    if enabled:
        _check_commandable(device, user)
        device.lost_mode = True
        device.lost_message = message or "This device is lost. Please contact the owner."
        device.lost_contact = contact
        device.lost_since = device.lost_since or _now()
    else:
        _clear_lost(device)
    command = DeviceCommand(
        device_id=device.id, user_id=user.id, kind="lost_mode", params={"enabled": enabled},
        requested_by_session=user.session_id, requested_from=requested_from[:120],
        expires_at=_now() + timedelta(seconds=settings.device_command_ttl_seconds),
    )
    db.add(command)
    db.commit()
    _wake(device, user.id, command)
    _notice(user.id, "Find My Device",
            f"Lost mode turned {'on' if enabled else 'off'} for {device.name} from {requested_from or 'another device'}.",
            tag=f"device-{device.id}")
    return _device_out(device, user, None)


def request_wipe_code(db: Session, user: CurrentUser) -> None:
    account = db.get_one(User, user.id)
    if not account.email:
        raise InvalidInput("Your account has no email address. Confirm with your password instead.")
    otp_service.issue(db, account.email, "device_wipe")


def wipe(db: Session, user: CurrentUser, device_id: uuid.UUID, password: str | None, code: str | None,
         requested_from: str) -> DeviceOut:
    """Erase ForYou from a lost device: sign it out now; it deletes its keys and data when it next connects."""
    device = _own_device(db, user.id, device_id, lock=True)
    if device.session_id == user.session_id:
        raise InvalidInput("You can't erase the device you're using. Sign out instead.", code="current_device")
    if device.wipe_requested_at is not None and device.wipe_completed_at is None:
        raise Conflict("Erase is already pending for this device", code="wipe_pending")
    _step_up(db, user, password, code)

    now = _now()
    session = db.get(AuthSession, device.session_id) if device.session_id else None
    token = device.fcm_token
    device.wipe_requested_at, device.wipe_completed_at = now, None
    device.wipe_token_hash = session.token_hash if session else None
    device.lost_mode, device.fcm_token = False, None
    _forget_locations(db, device)
    command = DeviceCommand(
        device_id=device.id, user_id=user.id, kind="wipe", params={}, requested_by_session=user.session_id,
        requested_from=requested_from[:120], status="pending" if session else "completed",
        detail="" if session else "The device was already signed out",
        expires_at=now + timedelta(days=COMMAND_AUDIT_DAYS), completed_at=None if session else now,
    )
    db.add(command)
    if session is not None:
        device.session_id = None
        db.flush()
        db.delete(session)
    db.commit()

    if session is not None:
        hub.disconnect_session(session.id)
    if token:
        push_service.submit(fcm_service.send_data, token, {
            "type": "fmd", "command": "wipe", "command_id": str(command.id), "device_id": str(device.id)})
    _notice(user.id, "Device erase started",
            f"{device.name} was signed out and will erase ForYou the next time it connects. "
            f"Requested from {requested_from or 'another device'}.", tag=f"device-{device.id}")
    return _device_out(device, user, None)


def wiped_by_token(db: Session, token_hash: bytes) -> bool:
    """Called when a session cookie no longer resolves: was this device remotely erased?"""
    device = db.scalar(select(Device).where(Device.wipe_token_hash == token_hash))
    if device is None:
        return False
    if device.wipe_completed_at is None:
        now = _now()
        device.wipe_completed_at = now
        db.execute(update(DeviceCommand)
                   .where(DeviceCommand.device_id == device.id, DeviceCommand.kind == "wipe",
                          DeviceCommand.status.in_(("pending", "delivered")))
                   .values(status="completed", completed_at=now, detail="The device erased itself"))
        db.commit()
        hub.notify([device.user_id], {"type": "device_update", "device_id": str(device.id)})
        _notice(device.user_id, "Device erased", f"{device.name} connected and erased ForYou.", tag=f"device-{device.id}")
    return True


# ---------------------------------------------------------------- housekeeping
def delete_expired(db: Session) -> None:
    now = _now()
    db.execute(update(DeviceCommand)
               .where(DeviceCommand.status.in_(("pending", "delivered")), DeviceCommand.expires_at < now)
               .values(status="expired"))
    db.execute(delete(DeviceCommand).where(DeviceCommand.created_at < now - timedelta(days=COMMAND_AUDIT_DAYS)))
    db.execute(delete(DeviceLocation).where(
        DeviceLocation.received_at < now - timedelta(days=settings.device_location_retention_days)))
    db.execute(delete(Device).where(
        Device.session_id.is_(None), Device.wipe_requested_at.is_(None),
        func.coalesce(Device.last_seen_at, Device.created_at) < now - timedelta(days=SIGNED_OUT_DEVICE_DAYS)))


# ---------------------------------------------------------------- helpers
def _check_commandable(device: Device, user: CurrentUser) -> None:
    if device.session_id == user.session_id:
        raise InvalidInput("This is the device you're using right now.", code="current_device")
    if device.session_id is None:
        raise Conflict("This device is signed out, so it can't be reached. Its last known location is shown.",
                       code="device_signed_out")
    if not device.find_enabled:
        raise Conflict("Find My Device is turned off on this device.", code="find_disabled")


def _step_up(db: Session, user: CurrentUser, password: str | None, code: str | None) -> None:
    account = db.get_one(User, user.id)
    if code:
        if not account.email:
            raise InvalidInput("Your account has no email address. Confirm with your password instead.")
        otp_service.verify(db, account.email, "device_wipe", code)
    elif not verify_password(account.password_hash, password or ""):
        raise Forbidden("Password is incorrect", code="bad_password")


def _clear_lost(device: Device) -> None:
    device.lost_mode, device.lost_message, device.lost_contact, device.lost_since = False, "", "", None


def _forget_locations(db: Session, device: Device) -> None:
    db.execute(delete(DeviceLocation).where(DeviceLocation.device_id == device.id))
    device.last_location_at = None


def _trim_history(db: Session, device_id: uuid.UUID) -> None:
    keep = (select(DeviceLocation.id).where(DeviceLocation.device_id == device_id)
            .order_by(DeviceLocation.recorded_at.desc()).limit(settings.device_location_history))
    db.execute(delete(DeviceLocation).where(DeviceLocation.device_id == device_id, DeviceLocation.id.not_in(keep)))


def _wake(device: Device, user_id: uuid.UUID, command: DeviceCommand) -> None:
    # Open app (any instance): the device's own socket sees this and fetches its commands.
    hub.notify([user_id], {"type": "device_command", "device_id": str(device.id)})
    # Closed app: a data-only push wakes the native app, which acts without opening.
    if device.fcm_token:
        data = {"type": "fmd", "command": command.kind, "command_id": str(command.id), "device_id": str(device.id)}
        if command.kind == "ring":
            data["seconds"] = str(command.params.get("seconds", 30))
        push_service.submit(fcm_service.send_data, device.fcm_token, data)


def _notice(user_id: uuid.UUID, title: str, body: str, *, tag: str) -> None:
    """Security notice on every device of the owner (an account intruder can't act silently)."""
    push_service.notify(user_id, {"type": "device", "title": title, "body": body, "tag": tag})


def _command_out(command: DeviceCommand) -> CommandOut:
    return CommandOut(id=command.id, kind=command.kind, status=command.status, detail=command.detail,
                      requested_from=command.requested_from, created_at=command.created_at,
                      completed_at=command.completed_at)
