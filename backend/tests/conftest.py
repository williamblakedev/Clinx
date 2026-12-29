"""Shared fixtures. The API tests run on a real, disposable Postgres (no Docker needed)."""

from __future__ import annotations

import os

# Set before anything imports app.config, so a developer's .env can't leak into the tests.
os.environ.update(
    LLM_STUB="true",
    ANTHROPIC_API_KEY="",
    OPENAI_API_KEY="",
    JWT_SECRET="test-secret-" + "x" * 40,
    ADMIN_EMAIL="admin@clinx.test",
    ADMIN_PASSWORD="pw",
)

import pytest  # noqa: E402

PASSWORD = "pw"


@pytest.fixture(scope="session")
def api(tmp_path_factory):
    """TestClient on the real app; only object storage and the Celery queue are faked."""
    import pgserver
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine

    server = pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="delete")
    url = server.get_uri().replace("postgresql://", "postgresql+psycopg://")

    from app import db, main, tasks
    from app.routers import documents

    db.engine = create_engine(url, pool_pre_ping=True)
    db.SessionLocal.configure(bind=db.engine)

    blobs: dict[str, bytes] = {}
    mp = pytest.MonkeyPatch()
    mp.setattr(main, "ensure_bucket", lambda: None)
    mp.setattr(documents, "put_object", lambda key, data, content_type=None: blobs.update({key: data}))
    mp.setattr(documents, "get_object_bytes", blobs.__getitem__)
    mp.setattr(tasks, "get_object_bytes", blobs.__getitem__)
    mp.setattr(documents.process_document, "delay", lambda doc_id: None)
    mp.setattr(documents.reprocess_document, "delay", lambda doc_id: None)
    with TestClient(main.app) as client:
        yield client
    mp.undo()
    db.engine.dispose()
    server.cleanup()
