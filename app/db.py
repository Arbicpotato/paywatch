from typing import Optional

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool

from .config import get_settings


class Base(DeclarativeBase):
    pass


engine: Optional[Engine] = None
SessionLocal: Optional[sessionmaker] = None


def init_engine(url: Optional[str] = None) -> Engine:
    """Create the engine and session factory. Called once at startup (and once per test)."""
    global engine, SessionLocal
    if engine is not None:
        engine.dispose()
    url = url or get_settings().database_url
    if url.startswith("sqlite"):
        # In-memory SQLite for tests: one shared connection so every thread sees the same data.
        engine = create_engine(
            url, connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
    else:
        engine = create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=10)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=True)
    return engine


_PG_APPEND_ONLY = [
    """
    CREATE OR REPLACE FUNCTION audit_events_immutable() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION 'audit_events is append-only';
    END;
    $$ LANGUAGE plpgsql
    """,
    "DROP TRIGGER IF EXISTS audit_events_no_change ON audit_events",
    """
    CREATE TRIGGER audit_events_no_change
    BEFORE UPDATE OR DELETE ON audit_events
    FOR EACH ROW EXECUTE FUNCTION audit_events_immutable()
    """,
]


def init_db() -> None:
    """Create tables. For a hackathon this is enough; a real deployment would use Alembic migrations."""
    from . import models  # noqa: F401  (registers the tables)

    Base.metadata.create_all(engine)
    if engine.dialect.name == "postgresql":
        # The database itself refuses to change or delete audit rows, even for buggy code.
        with engine.begin() as conn:
            for stmt in _PG_APPEND_ONLY:
                conn.exec_driver_sql(stmt)
