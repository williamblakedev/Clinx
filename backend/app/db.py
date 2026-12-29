from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings

settings = get_settings()

engine = create_engine(settings.database_url, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    """FastAPI dependency that yields a scoped DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create tables, install the append-only audit guard, and run migrations.

    Tables are created via ``create_all`` (so fresh DBs land at the latest
    schema); the explicit, versioned migration steps in ``migrations.py`` then
    bring older pilot databases up to date and backfill tenant scoping. The
    append-only trigger is what makes the audit log trustworthy (no UPDATE/DELETE).
    """
    # Import models so they register on Base.metadata before create_all.
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)

    append_only_guard = """
    CREATE OR REPLACE FUNCTION clinx_block_audit_mutation()
    RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION 'audit_log is append-only; % is not permitted', TG_OP;
    END;
    $$ LANGUAGE plpgsql;

    DROP TRIGGER IF EXISTS clinx_audit_append_only ON audit_log;
    CREATE TRIGGER clinx_audit_append_only
        BEFORE UPDATE OR DELETE ON audit_log
        FOR EACH ROW EXECUTE FUNCTION clinx_block_audit_mutation();
    """
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(text(append_only_guard))

    from .migrations import run_migrations

    run_migrations(engine)
