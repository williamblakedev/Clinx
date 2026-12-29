"""Append-only audit logging with a tamper-evident SHA-256 hash chain."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import AuditLog

# Serialises appends to the chain across API and worker processes (arbitrary constant).
_CHAIN_LOCK_ID = 0x436C696E78


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(entry: dict) -> str:
    return json.dumps(entry, sort_keys=True, default=str, ensure_ascii=False)


def compute_entry_hash(prev_hash: str | None, core: dict) -> str:
    payload = (prev_hash or "") + "|" + _canonical(core)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _utc_iso(value: datetime) -> str:
    """Hash timestamps in UTC, whatever timezone the database session returns them in."""
    return value.astimezone(timezone.utc).isoformat()


def _latest_entry(db: Session) -> AuditLog | None:
    return db.scalars(
        select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(1)
    ).first()


def lock_chain(db: Session) -> None:
    """Take the append lock until the transaction ends (re-entrant).

    Call it before reading document state that a sign-off decision depends on, so
    the state can't change between the check and the write.
    """
    db.execute(select(func.pg_advisory_xact_lock(_CHAIN_LOCK_ID)))


def record(
    db: Session,
    *,
    event_type: str,
    document_id: str | None = None,
    organization_id: str | None = None,
    actor: str = "system",
    action_type: str | None = None,
    user_id: str | None = None,
    session_id: str | None = None,
    before: dict | None = None,
    after: dict | None = None,
    payload: dict | None = None,
) -> AuditLog:
    """Append an immutable, hash-chained audit entry.

    Callers are responsible for committing the surrounding transaction. The chain
    lock is held until then, so commit promptly after recording.
    """
    # Lock before flushing so concurrent writers can't link to the same entry.
    lock_chain(db)

    entry_id = str(uuid.uuid4())
    created_at = _now()
    latest = _latest_entry(db)
    prev_hash = latest.entry_hash if latest else None
    if latest is not None and created_at <= latest.created_at:
        # Chain order is created_at order; keep it strict even if clocks disagree.
        created_at = latest.created_at + timedelta(microseconds=1)

    core = {
        "id": entry_id,
        "organization_id": organization_id,
        "document_id": document_id,
        "event_type": event_type,
        "action_type": action_type,
        "actor": actor,
        "user_id": user_id,
        "session_id": session_id,
        "before": before,
        "after": after,
        "payload": payload or {},
        "created_at": _utc_iso(created_at),
    }
    entry_hash = compute_entry_hash(prev_hash, core)

    entry = AuditLog(
        id=entry_id,
        organization_id=organization_id,
        document_id=document_id,
        event_type=event_type,
        action_type=action_type,
        actor=actor,
        user_id=user_id,
        session_id=session_id,
        before=before,
        after=after,
        payload=payload or {},
        prev_hash=prev_hash,
        entry_hash=entry_hash,
        created_at=created_at,
    )
    db.add(entry)
    # Sessions don't autoflush: without this, the next record() in the same
    # transaction would miss this entry and fork the chain.
    db.flush()
    return entry


def verify_chain(db: Session, organization_id: str | None = None) -> dict:
    """Recompute the hash chain to detect tampering. Returns a summary."""
    rows = db.scalars(
        select(AuditLog).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    ).all()

    prev = None
    broken: list[str] = []
    checked = 0
    for r in rows:
        # The chain is global; we recompute against the true previous entry.
        core = {
            "id": r.id,
            "organization_id": r.organization_id,
            "document_id": r.document_id,
            "event_type": r.event_type,
            "action_type": r.action_type,
            "actor": r.actor,
            "user_id": r.user_id,
            "session_id": r.session_id,
            "before": r.before,
            "after": r.after,
            "payload": r.payload or {},
            "created_at": _utc_iso(r.created_at),
        }
        expected = compute_entry_hash(prev, core)
        if organization_id is None or r.organization_id == organization_id:
            checked += 1
            if r.entry_hash != expected:
                broken.append(r.id)
        prev = r.entry_hash

    return {"checked": checked, "tampered_entries": broken, "intact": not broken}
