"""Find My Device HTTP API.

/self/...   — called BY a device about itself (identified by its session cookie)
/{id}/...   — called by the owner from any of their other signed-in devices
"""

from uuid import UUID

from fastapi import APIRouter, Request, status

from app.core.rate_limit import limiter
from app.core.security import client_ip
from app.modules.devices import service
from app.modules.devices.schemas import (
    AckIn, CommandOut, DeviceDetailOut, DeviceOut, DeviceSelfIn, FindIn, HeartbeatIn, LocationIn, LostModeIn, RenameIn,
    RingIn, SelfStateOut, UnlockIn, WipeIn,
)
from app.modules.accounts.deps import AuthUser, DbSession

router = APIRouter(prefix="/api/v1/devices", tags=["find my device"])


def _from(request: Request) -> str:
    """Short, human label of the requesting browser/app for audit and notices (never trusted for auth)."""
    ua = request.headers.get("user-agent", "")
    browser = next((b for b in ("Edg", "Firefox", "Chrome", "Safari") if b in ua), "a browser")
    browser = {"Edg": "Edge"}.get(browser, browser)
    system = next((s for s in ("Android", "iPhone", "iPad", "Windows", "Mac OS", "Linux") if s in ua), "")
    system = {"Mac OS": "Mac"}.get(system, system)
    if "ForYouApp" in ua or browser == "a browser" and system in ("Android", "iPhone"):
        return f"the {system or 'mobile'} app"
    return f"{browser} on {system}" if system else browser


# ---------------------------------------------------------------- this device
@router.put("/self", response_model=SelfStateOut)
def register_self(body: DeviceSelfIn, user: AuthUser, db: DbSession) -> SelfStateOut:
    limiter.hit(f"dev-register:{user.session_id}", limit=30, window_seconds=3600)
    return service.register_self(db, user, body)


@router.get("/self", response_model=SelfStateOut)
def get_self(user: AuthUser, db: DbSession) -> SelfStateOut:
    limiter.hit(f"dev-self:{user.session_id}", limit=60, window_seconds=60)
    return service.get_self(db, user)


@router.post("/self/find", response_model=SelfStateOut)
def set_find(body: FindIn, user: AuthUser, db: DbSession) -> SelfStateOut:
    limiter.hit(f"dev-register:{user.session_id}", limit=30, window_seconds=3600)
    return service.set_find_enabled(db, user, body.enabled)


@router.post("/self/heartbeat", response_model=SelfStateOut)
def heartbeat(body: HeartbeatIn, user: AuthUser, db: DbSession) -> SelfStateOut:
    limiter.hit(f"dev-heartbeat:{user.session_id}", limit=30, window_seconds=60)
    return service.heartbeat(db, user, body)


@router.post("/self/location", status_code=status.HTTP_204_NO_CONTENT)
def report_location(body: LocationIn, user: AuthUser, db: DbSession) -> None:
    limiter.hit(f"dev-location:{user.session_id}", limit=120, window_seconds=600)
    service.report_location(db, user, body)


@router.post("/self/commands/{command_id}/ack", status_code=status.HTTP_204_NO_CONTENT)
def ack(command_id: UUID, body: AckIn, user: AuthUser, db: DbSession) -> None:
    limiter.hit(f"dev-ack:{user.session_id}", limit=60, window_seconds=60)
    service.ack(db, user, command_id, body.status, body.detail)


@router.post("/self/unlock", response_model=SelfStateOut)
def unlock(body: UnlockIn, request: Request, user: AuthUser, db: DbSession) -> SelfStateOut:
    # Shares the password-attempt budget with every other password check on the account.
    limiter.hit(f"password:{user.id}", limit=5, window_seconds=900)
    limiter.hit(f"verify-ip:{client_ip(request)}", limit=30, window_seconds=900)
    return service.unlock_lost_mode(db, user, body.password, body.code)


# ---------------------------------------------------------------- the owner's devices
@router.get("", response_model=list[DeviceOut])
def list_devices(user: AuthUser, db: DbSession) -> list[DeviceOut]:
    limiter.hit(f"dev-list:{user.id}", limit=120, window_seconds=60)
    return service.list_devices(db, user)


@router.post("/wipe-code", status_code=status.HTTP_202_ACCEPTED)
def wipe_code(request: Request, user: AuthUser, db: DbSession) -> dict[str, str]:
    limiter.hit(f"code-ip:{client_ip(request)}", limit=20, window_seconds=3600)
    limiter.hit(f"wipe-code:{user.id}", limit=3, window_seconds=900)
    service.request_wipe_code(db, user)
    return {"status": "sent"}


@router.get("/{device_id}", response_model=DeviceDetailOut)
def device_detail(device_id: UUID, user: AuthUser, db: DbSession) -> DeviceDetailOut:
    limiter.hit(f"dev-list:{user.id}", limit=120, window_seconds=60)
    return service.device_detail(db, user, device_id)


@router.patch("/{device_id}", response_model=DeviceOut)
def rename(device_id: UUID, body: RenameIn, user: AuthUser, db: DbSession) -> DeviceOut:
    limiter.hit(f"dev-edit:{user.id}", limit=30, window_seconds=600)
    return service.rename(db, user, device_id, body.name)


@router.delete("/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove(device_id: UUID, user: AuthUser, db: DbSession) -> None:
    limiter.hit(f"dev-edit:{user.id}", limit=30, window_seconds=600)
    service.remove(db, user, device_id)


@router.post("/{device_id}/locate", response_model=CommandOut, status_code=status.HTTP_202_ACCEPTED)
def locate(device_id: UUID, request: Request, user: AuthUser, db: DbSession) -> CommandOut:
    limiter.hit(f"dev-locate:{user.id}", limit=20, window_seconds=600)
    limiter.hit(f"dev-locate-device:{device_id}", limit=60, window_seconds=3600)
    return service.issue(db, user, device_id, "locate", {}, _from(request))


@router.post("/{device_id}/ring", response_model=CommandOut, status_code=status.HTTP_202_ACCEPTED)
def ring(device_id: UUID, body: RingIn, request: Request, user: AuthUser, db: DbSession) -> CommandOut:
    limiter.hit(f"dev-ring:{user.id}", limit=10, window_seconds=600)
    return service.issue(db, user, device_id, "ring", {"seconds": body.seconds}, _from(request))


@router.post("/{device_id}/stop-ring", response_model=CommandOut, status_code=status.HTTP_202_ACCEPTED)
def stop_ring(device_id: UUID, request: Request, user: AuthUser, db: DbSession) -> CommandOut:
    limiter.hit(f"dev-ring:{user.id}", limit=20, window_seconds=600)
    return service.issue(db, user, device_id, "stop_ring", {}, _from(request))


@router.post("/{device_id}/lost-mode", response_model=DeviceOut)
def lost_mode(device_id: UUID, body: LostModeIn, request: Request, user: AuthUser, db: DbSession) -> DeviceOut:
    limiter.hit(f"dev-lost:{user.id}", limit=10, window_seconds=600)
    return service.set_lost_mode(db, user, device_id, body.enabled, body.message, body.contact, _from(request))


@router.post("/{device_id}/wipe", response_model=DeviceOut)
def wipe(device_id: UUID, body: WipeIn, request: Request, user: AuthUser, db: DbSession) -> DeviceOut:
    limiter.hit(f"password:{user.id}", limit=5, window_seconds=900)
    limiter.hit(f"dev-wipe:{user.id}", limit=5, window_seconds=3600)
    return service.wipe(db, user, device_id, body.password, body.code, _from(request))
