"""Acting on a verified case's device on the owner's behalf.

How the admin acts without owning the device
- Each helper is scoped to exactly (case.user_id, case.device_id): the devices service looks the device
  up by BOTH ids, so nothing else on the account (and no other account) can be touched.
- Lost mode and ring reuse devices.service with an *owner stand-in*: a CurrentUser carrying the owner's
  id, role "user", and a fresh random session id that matches no real sign-in. The random session id
  means the "this is the device you're using" checks never misfire and `requested_by_session` points at
  nothing; nothing grants admin rights. The owner's devices still get the usual security notices.
- Erase can't reuse devices.service.wipe (it requires the owner's password or emailed code, which the
  admin must never have). The case verification (code from the account inbox + account details + FIR)
  plus the admin's authenticator step replaces that proof, so the same erase steps are done here.
"""

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.exceptions import Conflict, NotFound
from app.core.realtime import hub
from app.modules.accounts.models.auth_session import AuthSession
from app.modules.devices import service as devices_service
from app.modules.devices.models import Device, DeviceCommand, DeviceLocation
from app.modules.support.models import SupportCase
from app.modules.notifications.services import fcm_service, push_service
from app.modules.accounts.services.session_service import CurrentUser


def _owner_stand_in(case: SupportCase) -> CurrentUser:
    if case.user_id is None:
        raise ValueError("support case is not linked to an account")
    return CurrentUser(id=case.user_id, username="support", session_id=uuid.uuid4())


def _requested_from(case: SupportCase) -> str:
    return f"ForYou support (case {case.ref})"


def case_device(db: Session, case: SupportCase, *, lock: bool = False) -> Device:
    if case.user_id is None or case.device_id is None:
        raise NotFound("This case has no device.", code="no_device")
    stmt = select(Device).where(Device.id == case.device_id, Device.user_id == case.user_id)
    device = db.scalar(stmt.with_for_update() if lock else stmt)
    if device is None:
        raise NotFound("The case's device no longer exists.", code="no_device")
    return device


def set_lost_mode(db: Session, case: SupportCase, enabled: bool, message: str, contact: str) -> None:
    case_device(db, case)
    devices_service.set_lost_mode(db, _owner_stand_in(case), case.device_id, enabled, message, contact,
                                  _requested_from(case))


def ring(db: Session, case: SupportCase, seconds: int) -> None:
    case_device(db, case)
    devices_service.issue(db, _owner_stand_in(case), case.device_id, "ring", {"seconds": seconds},
                          _requested_from(case))


def erase(db: Session, case: SupportCase) -> None:
    """Same steps as devices.service.wipe: sign the device out now; it erases ForYou when it next connects."""
    device = case_device(db, case, lock=True)
    if device.wipe_requested_at is not None and device.wipe_completed_at is None:
        raise Conflict("Erase is already pending for this device.", code="wipe_pending")
    now = datetime.now(timezone.utc)
    requested_from = _requested_from(case)
    session = db.get(AuthSession, device.session_id) if device.session_id else None
    token = device.fcm_token
    device.wipe_requested_at, device.wipe_completed_at = now, None
    device.wipe_token_hash = session.token_hash if session else None
    device.lost_mode, device.fcm_token = False, None
    db.execute(delete(DeviceLocation).where(DeviceLocation.device_id == device.id))
    device.last_location_at = None
    command = DeviceCommand(
        device_id=device.id, user_id=device.user_id, kind="wipe", params={}, requested_by_session=None,
        requested_from=requested_from, status="pending" if session else "completed",
        detail="" if session else "The device was already signed out",
        expires_at=now + timedelta(days=devices_service.COMMAND_AUDIT_DAYS), completed_at=None if session else now,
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
    push_service.notify(device.user_id, {
        "type": "device", "title": "Device erase started",
        "body": f"{device.name} was signed out and will erase ForYou the next time it connects. Requested by {requested_from}.",
        "tag": f"device-{device.id}"})
