"""Hard-purge soft-deleted documents older than the retention window.

Soft-deleted documents (``deleted_at`` set) are retained until they age past
``RETENTION_DAYS``. This job then removes the PHI (object storage + extraction
rows) while preserving the immutable, hash-chained audit entries. Every purge is
itself audited. Run via cron or Celery beat.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app import audit
from app.config import get_settings
from app.db import SessionLocal
from app.models import Document
from app.storage import delete_object

settings = get_settings()


def purge(retention_days: int | None = None, *, dry_run: bool = False) -> int:
    days = settings.retention_days if retention_days is None else retention_days
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    db = SessionLocal()
    purged = 0
    try:
        docs = db.scalars(
            select(Document).where(
                Document.deleted_at.is_not(None),
                Document.deleted_at < cutoff,
            )
        ).all()

        for doc in docs:
            if dry_run:
                print(f"[dry-run] would purge {doc.id} ({doc.filename})")
                purged += 1
                continue

            try:
                delete_object(doc.object_key)
            except Exception as exc:  # noqa: BLE001
                print(f"warning: failed to delete object for {doc.id}: {exc}")

            audit.record(
                db,
                event_type="document.purged",
                action_type="purge",
                organization_id=doc.organization_id,
                document_id=doc.id,
                actor="retention-job",
                payload={"filename": doc.filename, "retention_days": days},
            )
            # Deleting the document cascades to extractions/fields/corrections.
            db.delete(doc)
            db.commit()
            purged += 1
            print(f"purged {doc.id} ({doc.filename})")
    finally:
        db.close()

    return purged


def main() -> None:
    parser = argparse.ArgumentParser(description="Purge expired soft-deleted documents")
    parser.add_argument("--days", type=int, default=None, help="Override RETENTION_DAYS")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    n = purge(args.days, dry_run=args.dry_run)
    print(f"{'Would purge' if args.dry_run else 'Purged'} {n} document(s)")


if __name__ == "__main__":
    main()
