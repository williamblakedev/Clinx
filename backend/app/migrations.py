"""Lightweight, explicit schema migration versioning (not full Alembic).

A single-row ``schema_version`` table tracks the applied version. ``MIGRATIONS``
is an ordered list of ``(version, fn)`` steps. On startup we run every step whose
version is greater than the stored version, each inside its own transaction, and
then bump ``schema_version``. Every step is written idempotently (``ADD COLUMN IF
NOT EXISTS`` etc.) so re-running is always safe.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.engine import Connection

from .config import get_settings
from .constants import DEFAULT_ORG_ID, ROLES

settings = get_settings()


def _exec(conn: Connection, statements: list[str]) -> None:
    for stmt in statements:
        conn.execute(text(stmt))


# --- v1: Phase 1 baseline (idempotent catch-up for older pilot DBs) ----------


def migrate_v1(conn: Connection) -> None:
    _exec(
        conn,
        [
            "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS model_version VARCHAR(128) DEFAULT ''",
            "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS prompt_version VARCHAR(32) DEFAULT ''",
            "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS document_type VARCHAR(64) DEFAULT 'unknown'",
            "ALTER TABLE extraction_fields ADD COLUMN IF NOT EXISTS source_text TEXT",
            "ALTER TABLE extraction_fields ADD COLUMN IF NOT EXISTS char_start INTEGER",
            "ALTER TABLE extraction_fields ADD COLUMN IF NOT EXISTS char_end INTEGER",
            "ALTER TABLE extraction_fields ADD COLUMN IF NOT EXISTS review_required BOOLEAN DEFAULT FALSE",
            "ALTER TABLE extraction_fields ADD COLUMN IF NOT EXISTS correction_required BOOLEAN DEFAULT FALSE",
        ],
    )


# --- v2: multi-tenancy, auth, workflow ---------------------------------------


def migrate_v2(conn: Connection) -> None:
    _exec(
        conn,
        [
            # organization_id on tenant-scoped tables.
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS organization_id VARCHAR(36) DEFAULT ''",
            "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS organization_id VARCHAR(36) DEFAULT ''",
            "ALTER TABLE corrections ADD COLUMN IF NOT EXISTS organization_id VARCHAR(36) DEFAULT ''",
            "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS organization_id VARCHAR(36)",
            # Workflow / collaboration columns on documents.
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS assigned_to VARCHAR(36)",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS locked_by VARCHAR(36)",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS locked_at TIMESTAMPTZ",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS llm_provider VARCHAR(32)",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS llm_model VARCHAR(128)",
            "CREATE INDEX IF NOT EXISTS ix_documents_organization_id ON documents (organization_id)",
            "CREATE INDEX IF NOT EXISTS ix_documents_assigned_to ON documents (assigned_to)",
            "CREATE INDEX IF NOT EXISTS ix_extractions_organization_id ON extractions (organization_id)",
            # Normalise legacy status values into the Phase 2 lifecycle.
            "UPDATE documents SET status = 'ready_for_review' WHERE status IN ('extracted', 'completed')",
        ],
    )

    # Seed reference roles.
    for role in ROLES:
        conn.execute(
            text(
                "INSERT INTO roles (name, description) VALUES (:n, :d) "
                "ON CONFLICT (name) DO NOTHING"
            ),
            {"n": role, "d": f"{role} role"},
        )

    # Seed the default organization so existing rows can be backfilled.
    conn.execute(
        text(
            "INSERT INTO organizations (id, name, slug, default_mode, require_approval, created_at) "
            "VALUES (:id, :name, :slug, :mode, FALSE, now()) "
            "ON CONFLICT (id) DO NOTHING"
        ),
        {
            "id": DEFAULT_ORG_ID,
            "name": settings.default_org_name,
            "slug": settings.default_org_slug,
            "mode": settings.deployment_mode,
        },
    )

    # Backfill organization_id on pre-existing rows.
    _exec(
        conn,
        [
            f"UPDATE documents SET organization_id = '{DEFAULT_ORG_ID}' "
            "WHERE organization_id IS NULL OR organization_id = ''",
            f"UPDATE extractions SET organization_id = '{DEFAULT_ORG_ID}' "
            "WHERE organization_id IS NULL OR organization_id = ''",
            f"UPDATE corrections SET organization_id = '{DEFAULT_ORG_ID}' "
            "WHERE organization_id IS NULL OR organization_id = ''",
            f"UPDATE audit_log SET organization_id = '{DEFAULT_ORG_ID}' "
            "WHERE organization_id IS NULL OR organization_id = ''",
        ],
    )


# --- v3: compliance, idempotency, schema versioning --------------------------


def migrate_v3(conn: Connection) -> None:
    _exec(
        conn,
        [
            # Approval + soft delete on documents.
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS approved_by VARCHAR(36)",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ",
            "CREATE INDEX IF NOT EXISTS ix_documents_deleted_at ON documents (deleted_at)",
            # Idempotency + schema version on extractions.
            "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(128)",
            "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS extraction_schema_version VARCHAR(16) DEFAULT ''",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_extractions_idempotency_key "
            "ON extractions (idempotency_key) WHERE idempotency_key IS NOT NULL",
            # Audit expansion + tamper-evident hash chain.
            "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS action_type VARCHAR(32)",
            "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS user_id VARCHAR(36)",
            "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS session_id VARCHAR(64)",
            "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS before JSONB",
            "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS after JSONB",
            "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS prev_hash VARCHAR(64)",
            "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS entry_hash VARCHAR(64)",
            "CREATE INDEX IF NOT EXISTS ix_audit_log_entry_hash ON audit_log (entry_hash)",
        ],
    )


# --- v4: evidence issues, reviewer-added rows, run cost ----------------------


def migrate_v4(conn: Connection) -> None:
    _exec(
        conn,
        [
            "ALTER TABLE extraction_fields ADD COLUMN IF NOT EXISTS issues JSONB NOT NULL DEFAULT '[]'",
            "ALTER TABLE extraction_fields ADD COLUMN IF NOT EXISTS is_manual BOOLEAN NOT NULL DEFAULT FALSE",
            "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS warnings JSONB NOT NULL DEFAULT '[]'",
            "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS llm_calls JSONB NOT NULL DEFAULT '[]'",
            # Null on older rows: their usage was never recorded.
            "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS input_tokens INTEGER",
            "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS output_tokens INTEGER",
            "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS cost_usd DOUBLE PRECISION",
            "ALTER TABLE extractions ADD COLUMN IF NOT EXISTS llm_latency_ms DOUBLE PRECISION",
        ],
    )


# --- v5: standard lab codes ---------------------------------------------------


def migrate_v5(conn: Connection) -> None:
    # Four new tables and no changes to old ones, so the models are the only definition.
    from .models import Base, CodeEntry, CodeMapping, CodeSet, ResultCode

    Base.metadata.create_all(conn, tables=[t.__table__ for t in (CodeSet, CodeEntry, ResultCode, CodeMapping)])
    from .coding.vectors import create_table

    create_table(conn)  # skipped when Postgres has no pgvector; the import command tries again


# --- v6: source positions and review decisions --------------------------------


def migrate_v6(conn: Connection) -> None:
    # Empty on older rows: their word positions were never kept. Reprocessing a document fills them in.
    _exec(
        conn,
        [
            "ALTER TABLE extraction_fields ADD COLUMN IF NOT EXISTS boxes JSONB NOT NULL DEFAULT '[]'",
            "ALTER TABLE extraction_fields ADD COLUMN IF NOT EXISTS decision JSONB NOT NULL DEFAULT '{}'",
        ],
    )


MIGRATIONS: list[tuple[int, Callable[[Connection], None]]] = [
    (1, migrate_v1),
    (2, migrate_v2),
    (3, migrate_v3),
    (4, migrate_v4),
    (5, migrate_v5),
    (6, migrate_v6),
]


def current_version(conn: Connection) -> int:
    row = conn.execute(text("SELECT version FROM schema_version WHERE id = 1")).first()
    return int(row[0]) if row else 0


def run_migrations(engine) -> int:
    """Apply all pending migration steps. Returns the resulting version."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO schema_version (id, version, applied_at) "
                "VALUES (1, 0, now()) ON CONFLICT (id) DO NOTHING"
            )
        )

    for version, fn in MIGRATIONS:
        with engine.begin() as conn:
            if current_version(conn) >= version:
                continue
            fn(conn)
            conn.execute(
                text("UPDATE schema_version SET version = :v, applied_at = now() WHERE id = 1"),
                {"v": version},
            )

    with engine.connect() as conn:
        return current_version(conn)
