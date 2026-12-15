"""Support cases API.

Public (no sign-in, strict per-IP / per-identifier limits, identical answers whether or not an account exists):
  POST /api/v1/support/cases               open a case                         → 202 {case_ref}
  POST /api/v1/support/cases/resend-code   email a new code to the account      → 202
  POST /api/v1/support/cases/verify-code   owner enters the code from the account email
  POST /api/v1/support/cases/cancel        "not you?" link from the account email
  POST /api/v1/support/location            owner's live-location link (token in the body, never in the URL)

Admin (admin account + authenticator step; every call is audited; never returns coordinates):
  /api/v1/support/admin/cases…
"""

import hashlib
from uuid import UUID

from fastapi import APIRouter, Query, Request, status

from app.core.exceptions import InvalidInput
from app.core.rate_limit import limiter
from app.core.security import client_ip
from app.modules.admin.router import Admin, FreshAdmin
from app.modules.support import service
from app.modules.support.models import STATUSES
from app.modules.support.schemas import (
    CaseIn, CaseRefIn, CheckIn, DeviceChoiceIn, EraseIn, LostModeIn, RingIn, TokenIn, VerifyCodeIn,
)
from app.modules.accounts.deps import DbSession

router = APIRouter(prefix="/api/v1/support", tags=["support"])

HOUR, DAY = 3600, 86400


def _key(value: str) -> str:
    """Rate-limit keys never hold the raw identifier or email."""
    return hashlib.sha256(value.encode()).hexdigest()[:32]


# ---------------------------------------------------------------- public
@router.post("/cases", status_code=status.HTTP_202_ACCEPTED)
def open_case(body: CaseIn, request: Request, db: DbSession) -> dict:
    ip = client_ip(request)
    limiter.hit(f"support-open-ip:{ip}", limit=5, window_seconds=HOUR)
    limiter.hit(f"support-open-ip-day:{ip}", limit=10, window_seconds=DAY)
    limiter.hit(f"support-open-id:{_key(body.identifier)}", limit=3, window_seconds=DAY)
    limiter.hit(f"support-open-contact:{_key(body.contact_email)}", limit=5, window_seconds=DAY)
    return service.open_case(db, body, ip)


@router.post("/cases/resend-code", status_code=status.HTTP_202_ACCEPTED)
def resend_code(body: CaseRefIn, request: Request, db: DbSession) -> dict:
    limiter.hit(f"support-code-ip:{client_ip(request)}", limit=10, window_seconds=HOUR)
    limiter.hit(f"support-resend:{body.case_ref}", limit=3, window_seconds=HOUR)
    service.resend_code(db, body.case_ref)
    return {"status": "accepted"}


@router.post("/cases/verify-code")
def verify_code(body: VerifyCodeIn, request: Request, db: DbSession) -> dict:
    ip = client_ip(request)
    limiter.hit(f"support-verify-ip:{ip}", limit=20, window_seconds=900)
    limiter.hit(f"support-verify-ref:{body.case_ref}", limit=10, window_seconds=900)
    return service.verify_code(db, body.case_ref, body.code, ip)


@router.post("/cases/cancel")
def cancel(body: TokenIn, request: Request, db: DbSession) -> dict:
    ip = client_ip(request)
    limiter.hit(f"support-cancel-ip:{ip}", limit=20, window_seconds=HOUR)
    return service.cancel(db, body.token, ip)


@router.post("/location")
def owner_location(body: TokenIn, request: Request, db: DbSession) -> dict:
    # A page refreshes every 30 s (~20 per 10 min); allow a few tabs, stop token guessing.
    limiter.hit(f"support-loc-ip:{client_ip(request)}", limit=120, window_seconds=600)
    limiter.hit(f"support-loc-token:{_key(body.token)}", limit=90, window_seconds=600)
    return service.owner_location(db, body.token)


# ---------------------------------------------------------------- admin
def _read(admin) -> None:
    limiter.hit(f"admin-read:{admin.id}", limit=300, window_seconds=60)


def _write(admin) -> None:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)


@router.get("/admin/cases")
def list_cases(admin: Admin, db: DbSession, status_filter: str = Query("", alias="status", max_length=20),
               page: int = Query(0, ge=0, le=10_000)) -> dict:
    _read(admin)
    if status_filter and status_filter not in STATUSES:
        raise InvalidInput("Unknown status", code="bad_status")
    return service.list_cases(db, status_filter, page)


@router.get("/admin/cases/{case_id}")
def case_detail(case_id: UUID, request: Request, admin: Admin, db: DbSession) -> dict:
    _read(admin)
    return service.case_detail(db, admin, case_id, client_ip(request))


@router.put("/admin/cases/{case_id}/checks")
def set_check(case_id: UUID, body: CheckIn, request: Request, admin: Admin, db: DbSession) -> dict:
    _write(admin)
    return service.set_check(db, admin, case_id, body.check, body.ok, client_ip(request))


@router.put("/admin/cases/{case_id}/device")
def choose_device(case_id: UUID, body: DeviceChoiceIn, request: Request, admin: Admin, db: DbSession) -> dict:
    _write(admin)
    return service.choose_device(db, admin, case_id, body.device_id, client_ip(request))


@router.post("/admin/cases/{case_id}/verify")
def verify(case_id: UUID, request: Request, admin: FreshAdmin, db: DbSession) -> dict:
    _write(admin)
    return service.mark_verified(db, admin, case_id, client_ip(request))


@router.post("/admin/cases/{case_id}/lost-mode")
def lost_mode(case_id: UUID, body: LostModeIn, request: Request, admin: FreshAdmin, db: DbSession) -> dict:
    _write(admin)
    limiter.hit(f"support-act:{case_id}", limit=20, window_seconds=HOUR)
    return service.lost_mode(db, admin, case_id, body.enabled, body.message, body.contact, client_ip(request))


@router.post("/admin/cases/{case_id}/ring")
def ring(case_id: UUID, body: RingIn, request: Request, admin: Admin, db: DbSession) -> dict:
    _write(admin)
    limiter.hit(f"support-act:{case_id}", limit=20, window_seconds=HOUR)
    return service.ring(db, admin, case_id, body.seconds, client_ip(request))


@router.post("/admin/cases/{case_id}/erase")
def erase(case_id: UUID, body: EraseIn, request: Request, admin: FreshAdmin, db: DbSession) -> dict:
    _write(admin)
    limiter.hit(f"support-act:{case_id}", limit=20, window_seconds=HOUR)
    return service.erase(db, admin, case_id, client_ip(request))


@router.post("/admin/cases/{case_id}/location-link")
def location_link(case_id: UUID, request: Request, admin: FreshAdmin, db: DbSession) -> dict:
    _write(admin)
    limiter.hit(f"support-link:{case_id}", limit=5, window_seconds=DAY)
    return service.send_location_link(db, admin, case_id, client_ip(request))


@router.post("/admin/cases/{case_id}/close")
def close(case_id: UUID, request: Request, admin: Admin, db: DbSession) -> dict:
    _write(admin)
    return service.close_case(db, admin, case_id, client_ip(request))
