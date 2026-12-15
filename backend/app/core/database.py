"""SQLAlchemy engine, session factory, request-scoped session dependency and migrations."""

from collections.abc import Iterator
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

BACKEND_DIR = Path(__file__).resolve().parents[2]
MIGRATION_LOCK_ID = 727_001


def _sqlalchemy_url(url: str) -> str:
    # Accept plain postgres URLs (as Neon/Render give them) and use the psycopg 3 driver.
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def _connect_args() -> dict:
    # prepare_threshold=None keeps it compatible with PgBouncer-style poolers (Neon, Supabase).
    args: dict = {"prepare_threshold": None, "connect_timeout": 10}
    if settings.db_statement_timeout_ms > 0:
        args["options"] = f"-c statement_timeout={settings.db_statement_timeout_ms}"
    return args


engine = create_engine(
    _sqlalchemy_url(settings.database_url),
    pool_size=settings.db_pool_max,
    max_overflow=settings.db_pool_overflow,
    # Under overload, fail fast (503 + Retry-After) instead of queueing requests until they all time out.
    pool_timeout=settings.db_pool_timeout_seconds,
    pool_pre_ping=True,  # free databases drop idle connections
    pool_recycle=300,
    connect_args=_connect_args(),
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request. Services commit explicitly."""
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def run_exclusive(lock_id: int, job) -> bool:
    """Run `job(db)` only if no other instance/worker is running it (pg_try_advisory_lock).

    Background jobs run in every worker; this keeps each periodic job single-flight across the fleet.
    """
    with SessionLocal() as db:
        got = db.scalar(text("SELECT pg_try_advisory_lock(:id)"), {"id": lock_id})
        if not got:
            return False
        try:
            job(db)
            return True
        finally:
            db.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": lock_id})
            db.commit()


def run_migrations() -> None:
    """Apply Alembic migrations to head, serialised by an advisory lock (safe with several instances)."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    with engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": MIGRATION_LOCK_ID})
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "heads")  # module branches are merged later; "heads" applies all
