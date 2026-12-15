"""Admin console API (/api/v1/admin) and the public feature list (/api/v1/platform/features).

Every admin endpoint needs: an admin account + a session confirmed with an authenticator code within
ADMIN_SESSION_HOURS. Only the two-step setup/verify endpoints work before that confirmation.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field

from app.core.exceptions import Forbidden
from app.core.rate_limit import limiter
from app.core.security import client_ip
from app.modules.admin import features, service
from app.modules.accounts.deps import AuthUser, DbSession
from app.modules.accounts.services.session_service import CurrentUser

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
public = APIRouter(prefix="/api/v1/platform", tags=["platform"])


def _admin_account(user: AuthUser) -> CurrentUser:
    if not user.is_admin:
        raise Forbidden("Admins only.", code="not_admin")
    return user


def _verified_admin(user: AuthUser) -> CurrentUser:
    _admin_account(user)
    if not service.session_verified(user):
        raise Forbidden("Enter the code from your authenticator app to open the admin console.",
                        code="admin_two_step_required")
    return user


AdminAccount = Annotated[CurrentUser, Depends(_admin_account)]
Admin = Annotated[CurrentUser, Depends(_verified_admin)]


class CodeIn(BaseModel):
    code: str = Field(pattern=r"^\d{6}$")


class FeatureIn(BaseModel):
    enabled: bool


class SuspendIn(BaseModel):
    reason: str = Field(default="", max_length=200)


# ---------------------------------------------------------------- public: which services are on
@public.get("/features")
def platform_features(_user: AuthUser) -> dict[str, bool]:
    return features.current()


# ---------------------------------------------------------------- two-step sign-in
@router.get("/two-step")
def two_step_status(user: AdminAccount, db: DbSession) -> dict:
    return service.two_step_status(db, user)


@router.post("/two-step/setup")
def two_step_setup(user: AdminAccount, db: DbSession) -> dict:
    limiter.hit(f"totp-setup:{user.id}", limit=5, window_seconds=3600)
    return service.start_two_step(db, user)


@router.post("/two-step/verify", status_code=status.HTTP_204_NO_CONTENT)
def two_step_verify(body: CodeIn, request: Request, user: AdminAccount, db: DbSession) -> None:
    limiter.hit(f"totp:{user.id}", limit=5, window_seconds=900)
    limiter.hit(f"totp-ip:{client_ip(request)}", limit=20, window_seconds=900)
    service.confirm_two_step(db, user, body.code, client_ip(request))


# ---------------------------------------------------------------- console
@router.get("/features")
def list_features(_admin: Admin) -> list[dict]:
    return service.list_features()


@router.put("/features/{key}")
def set_feature(key: str, body: FeatureIn, request: Request, admin: Admin, db: DbSession) -> list[dict]:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)
    return service.set_feature(db, admin, key, body.enabled, client_ip(request))


@router.get("/users")
def list_users(admin: Admin, db: DbSession, q: str = Query("", max_length=100), page: int = Query(0, ge=0, le=10_000)) -> dict:
    limiter.hit(f"admin-read:{admin.id}", limit=300, window_seconds=60)
    return service.list_users(db, q, page)


@router.post("/users/{user_id}/suspend", status_code=status.HTTP_204_NO_CONTENT)
def suspend(user_id: UUID, body: SuspendIn, request: Request, admin: Admin, db: DbSession) -> None:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)
    service.suspend(db, admin, user_id, body.reason.strip(), client_ip(request))


@router.post("/users/{user_id}/unsuspend", status_code=status.HTTP_204_NO_CONTENT)
def unsuspend(user_id: UUID, request: Request, admin: Admin, db: DbSession) -> None:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)
    service.unsuspend(db, admin, user_id, client_ip(request))


@router.post("/users/{user_id}/sign-out")
def sign_out(user_id: UUID, request: Request, admin: Admin, db: DbSession) -> dict:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)
    return {"sessions_ended": service.sign_out_everywhere(db, admin, user_id, client_ip(request))}


@router.get("/audit")
def audit_log(admin: Admin, db: DbSession, page: int = Query(0, ge=0, le=100_000),
              action: str = Query("", max_length=60)) -> dict:
    limiter.hit(f"admin-read:{admin.id}", limit=300, window_seconds=60)
    return service.audit_page(db, page, action=action)
