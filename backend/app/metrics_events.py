"""Helpers for writing the append-only metrics_events stream."""

from __future__ import annotations

from sqlalchemy.orm import Session

from .models import MetricsEvent


def record_metric(
    db: Session,
    *,
    organization_id: str,
    event_type: str,
    document_id: str | None = None,
    value: float | None = None,
    actor: str = "system",
    payload: dict | None = None,
) -> MetricsEvent:
    """Append a metrics event. Caller commits the surrounding transaction."""
    event = MetricsEvent(
        organization_id=organization_id,
        document_id=document_id,
        event_type=event_type,
        value=value,
        actor=actor,
        payload=payload or {},
    )
    db.add(event)
    return event
