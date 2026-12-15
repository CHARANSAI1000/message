import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from app.core import redis as redis_conn
from app.core.config import settings
from app.core.database import engine, run_exclusive, run_migrations
from app.core.exceptions import register_exception_handlers
from app.core.middleware import LoadShedMiddleware, PublicDataCompression, SecurityMiddleware
from app.core.realtime import hub
import app.all_models  # noqa: F401  (register every table before the app starts)
from app.routes import all_routers
from app.maintenance import cleanup_expired

CLEANUP_LOCK_ID = 727_002

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
log = logging.getLogger("app")


async def _cleanup_loop() -> None:
    if settings.cleanup_interval_seconds <= 0:
        return
    while True:
        try:
            # Every worker runs this loop; the advisory lock makes one of them do the work.
            await asyncio.to_thread(run_exclusive, CLEANUP_LOCK_ID, lambda _db: cleanup_expired())
        except Exception:  # never log message contents; only the failure
            log.exception("Cleanup failed")
        await asyncio.sleep(settings.cleanup_interval_seconds)


def _ensure_admin() -> None:
    from app.core.database import SessionLocal
    from app.modules.admin.service import ensure_admin

    with SessionLocal() as db:
        ensure_admin(db)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await asyncio.to_thread(run_migrations)
    await asyncio.to_thread(_ensure_admin)
    from app.core import runtime_config as rc

    if settings.is_production and not await asyncio.to_thread(rc.email_delivery_enabled):
        log.warning("Email is not set up: sign-up and sign-in codes can't be sent. Configure it in Admin → Settings.")
    await hub.start()
    task = asyncio.create_task(_cleanup_loop())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await hub.stop()
        from app.modules.weather import http as weather_http
        await weather_http.close()
        await redis_conn.close()
        engine.dispose()


app = FastAPI(
    title="ForYou Platform API",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None,
    openapi_url=None if settings.is_production else "/openapi.json",
)
# Added inner → outer: load shedding is outermost so a rejected request costs almost nothing.
app.add_middleware(PublicDataCompression)
app.add_middleware(SecurityMiddleware)
app.add_middleware(LoadShedMiddleware)
register_exception_handlers(app)
for router, dependencies in all_routers:
    app.include_router(router, dependencies=dependencies)


class SPAStaticFiles(StaticFiles):
    """Serve the built React app; unknown non-API paths fall back to index.html."""

    async def get_response(self, path: str, scope: Scope):
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404 or path.startswith("api/"):
                raise
            response = await super().get_response("index.html", scope)
        response.headers["cache-control"] = (
            "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
        )
        return response


if (settings.static_dir / "index.html").is_file():
    app.mount("/", SPAStaticFiles(directory=settings.static_dir, html=True), name="web")
else:
    log.info("No built web client at %s; serving API only", settings.static_dir)
