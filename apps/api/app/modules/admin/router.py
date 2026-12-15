"""Admin console API (/api/v1/admin) and the public feature list (/api/v1/platform/features).

Every admin endpoint needs an admin account and a console session unlocked within ADMIN_SESSION_HOURS.
When two-step is on, the session is unlocked by an authenticator code; otherwise it uses the account password.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field

from app.core.exceptions import Forbidden
from app.core.rate_limit import limiter
from app.core.security import client_ip
from app.modules.admin import config_service, features, security, service
from app.modules.accounts.deps import AuthUser, DbSession
from app.modules.accounts.services.session_service import CurrentUser

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
public = APIRouter(prefix="/api/v1/platform", tags=["platform"])


def _admin_account(request: Request, user: AuthUser) -> CurrentUser:
    if not user.is_admin:
        raise Forbidden("Admins only.", code="not_admin")
    security.check_network(request)
    return user


def _unlocked_admin(request: Request, user: AuthUser, db: DbSession) -> CurrentUser:
    _admin_account(request, user)
    security.require_unlocked(db, user)  # unlocked on this sign-in, not idle
    return user


def _fresh_admin(request: Request, user: AuthUser, db: DbSession) -> CurrentUser:
    _admin_account(request, user)
    security.require_fresh(db, user)  # sensitive action: confirmed within the last few minutes
    return user


AdminAccount = Annotated[CurrentUser, Depends(_admin_account)]
Admin = Annotated[CurrentUser, Depends(_unlocked_admin)]
FreshAdmin = Annotated[CurrentUser, Depends(_fresh_admin)]  # for changes that matter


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
    return security.status(db, user)


@router.post("/two-step/setup")
def two_step_setup(user: AdminAccount, db: DbSession) -> dict:
    limiter.hit(f"totp-setup:{user.id}", limit=10, window_seconds=3600)
    if not security.can_start_setup(db, user):
        raise Forbidden("Unlock the admin console first, then set up two-step sign-in.", code="admin_two_step_required")
    return service.start_two_step(db, user)


class PasswordIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)


@router.post("/unlock/password", status_code=status.HTTP_204_NO_CONTENT)
def unlock_with_password(body: PasswordIn, request: Request, user: AdminAccount, db: DbSession) -> None:
    limiter.hit(f"password:{user.id}", limit=5, window_seconds=900)
    limiter.hit(f"totp-ip:{client_ip(request)}", limit=20, window_seconds=900)
    security.unlock_with_password(db, user, body.password, request)


@router.post("/two-step/disable", status_code=status.HTTP_204_NO_CONTENT)
def two_step_disable(body: CodeIn, request: Request, admin: Admin, db: DbSession) -> None:
    limiter.hit(f"totp:{admin.id}", limit=5, window_seconds=900)
    security.disable_two_step(db, admin, body.code, request)


@router.post("/two-step/verify", status_code=status.HTTP_204_NO_CONTENT)
def two_step_verify(body: CodeIn, request: Request, user: AdminAccount, db: DbSession) -> None:
    limiter.hit(f"totp:{user.id}", limit=5, window_seconds=900)
    limiter.hit(f"totp-ip:{client_ip(request)}", limit=20, window_seconds=900)
    security.unlock_with_code(db, user, body.code, request)


class RecoveryIn(BaseModel):
    code: str = Field(min_length=10, max_length=20)


@router.post("/two-step/recovery")
def unlock_with_recovery(body: RecoveryIn, request: Request, user: AdminAccount, db: DbSession) -> dict:
    limiter.hit(f"totp:{user.id}", limit=5, window_seconds=900)
    limiter.hit(f"totp-ip:{client_ip(request)}", limit=20, window_seconds=900)
    return {"recovery_codes_left": security.unlock_with_recovery_code(db, user, body.code, request)}


class CredentialIn(BaseModel):
    credential: dict = Field(max_length=20)
    name: str = Field(default="", max_length=60)


@router.post("/passkeys/auth/options")
def passkey_auth_options(request: Request, user: AdminAccount, db: DbSession) -> dict:
    limiter.hit(f"passkey:{user.id}", limit=30, window_seconds=900)
    return security.authentication_options(db, user, request)


@router.post("/passkeys/auth/verify", status_code=status.HTTP_204_NO_CONTENT)
def passkey_auth_verify(body: CredentialIn, request: Request, user: AdminAccount, db: DbSession) -> None:
    limiter.hit(f"totp:{user.id}", limit=10, window_seconds=900)
    security.unlock_with_passkey(db, user, body.credential, request)


@router.get("/passkeys")
def passkeys(admin: Admin, db: DbSession) -> list[dict]:
    return security.list_passkeys(db, admin.id)


@router.post("/passkeys/register/options")
def passkey_register_options(request: Request, admin: FreshAdmin, db: DbSession) -> dict:
    limiter.hit(f"passkey:{admin.id}", limit=30, window_seconds=900)
    return security.registration_options(db, admin, request)


@router.post("/passkeys/register/verify")
def passkey_register_verify(body: CredentialIn, request: Request, admin: FreshAdmin, db: DbSession) -> dict:
    limiter.hit(f"passkey:{admin.id}", limit=30, window_seconds=900)
    return security.register_passkey(db, admin, body.credential, body.name, request)


@router.delete("/passkeys/{passkey_id}", status_code=status.HTTP_204_NO_CONTENT)
def passkey_remove(passkey_id: UUID, request: Request, admin: FreshAdmin, db: DbSession) -> None:
    security.remove_passkey(db, admin, passkey_id, request)


@router.post("/recovery-codes")
def recovery_codes(request: Request, admin: FreshAdmin, db: DbSession) -> dict:
    limiter.hit(f"admin-write:{admin.id}", limit=10, window_seconds=600)
    return {"codes": security.new_recovery_codes(db, admin, request)}


# ---------------------------------------------------------------- console
@router.get("/features")
def list_features(_admin: Admin) -> list[dict]:
    return service.list_features()


@router.put("/features/{key}")
def set_feature(key: str, body: FeatureIn, request: Request, admin: FreshAdmin, db: DbSession) -> list[dict]:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)
    return service.set_feature(db, admin, key, body.enabled, client_ip(request))


@router.get("/users")
def list_users(admin: Admin, db: DbSession, q: str = Query("", max_length=100), page: int = Query(0, ge=0, le=10_000)) -> dict:
    limiter.hit(f"admin-read:{admin.id}", limit=300, window_seconds=60)
    return service.list_users(db, q, page)


@router.post("/users/{user_id}/suspend", status_code=status.HTTP_204_NO_CONTENT)
def suspend(user_id: UUID, body: SuspendIn, request: Request, admin: FreshAdmin, db: DbSession) -> None:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)
    service.suspend(db, admin, user_id, body.reason.strip(), client_ip(request))


@router.post("/users/{user_id}/unsuspend", status_code=status.HTTP_204_NO_CONTENT)
def unsuspend(user_id: UUID, request: Request, admin: FreshAdmin, db: DbSession) -> None:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)
    service.unsuspend(db, admin, user_id, client_ip(request))


@router.post("/users/{user_id}/sign-out")
def sign_out(user_id: UUID, request: Request, admin: FreshAdmin, db: DbSession) -> dict:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)
    return {"sessions_ended": service.sign_out_everywhere(db, admin, user_id, client_ip(request))}


@router.get("/audit")
def audit_log(admin: Admin, db: DbSession, page: int = Query(0, ge=0, le=100_000),
              action: str = Query("", max_length=60)) -> dict:
    limiter.hit(f"admin-read:{admin.id}", limit=300, window_seconds=60)
    return service.audit_page(db, page, action=action)


# ---------------------------------------------------------------- platform settings (integrations)
class ConfigIn(BaseModel):
    values: dict[str, str] = Field(max_length=40)


@router.get("/config")
def get_config(admin: Admin) -> list[dict]:
    limiter.hit(f"admin-read:{admin.id}", limit=300, window_seconds=60)
    return config_service.describe()


@router.put("/config")
def save_config(body: ConfigIn, request: Request, admin: FreshAdmin, db: DbSession) -> list[dict]:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)
    return config_service.save(db, admin, body.values, client_ip(request))


@router.delete("/config/{key}")
def clear_config(key: str, request: Request, admin: FreshAdmin, db: DbSession) -> list[dict]:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)
    return config_service.clear(db, admin, key, client_ip(request))


@router.post("/config/generate/{what}")
def generate_config(what: str, request: Request, admin: FreshAdmin, db: DbSession) -> list[dict]:
    limiter.hit(f"admin-write:{admin.id}", limit=30, window_seconds=600)
    return config_service.generate(db, admin, what, client_ip(request))


@router.post("/config/test-email")
def test_email(request: Request, admin: Admin, db: DbSession) -> dict:
    limiter.hit(f"admin-test-email:{admin.id}", limit=5, window_seconds=600)
    return config_service.send_test_email(db, admin, client_ip(request))
