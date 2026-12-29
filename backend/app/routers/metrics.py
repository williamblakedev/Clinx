from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth.deps import AuthContext, get_current_user
from ..db import get_db
from ..models import (
    Correction,
    Document,
    DocumentStatus,
    Extraction,
    ExtractionField,
    MetricsEvent,
)
from ..schemas import field_routing_flags

router = APIRouter(prefix="/metrics", tags=["metrics"])

REVIEWED_STATUSES = (
    DocumentStatus.VALIDATED,
    DocumentStatus.APPROVED,
    DocumentStatus.EXPORTED,
)

_WS = re.compile(r"\s+")
_NUM = re.compile(r"-?\d+(?:\.\d+)?")


def _norm(s: str | None) -> str:
    if s is None:
        return ""
    return _WS.sub(" ", s.strip().lower())


def _numeric_core(s: str) -> str | None:
    m = _NUM.search(s)
    return m.group(0) if m else None


def _edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _severity(machine: str | None, corrected: str | None) -> str:
    """Categorize a correction as none | minor | major."""
    nm, nc = _norm(machine), _norm(corrected)
    if nm == nc:
        return "none"
    # Same numeric core (e.g. unit/format only) -> minor.
    cm, cc = _numeric_core(nm), _numeric_core(nc)
    if cm is not None and cm == cc:
        return "minor"
    # Small edit distance relative to length -> minor.
    longest = max(len(nm), len(nc), 1)
    if _edit_distance(nm, nc) <= max(1, longest // 5):
        return "minor"
    return "major"


@router.get("/accuracy")
def accuracy(
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Field-level accuracy on human-reviewed documents.

    Compares the machine ``value`` to the human ``corrected_value`` and reports
    a clinically meaningful breakdown rather than a single correct/total ratio.
    """
    docs = db.scalars(
        select(Document).where(
            Document.organization_id == ctx.organization_id,
            Document.deleted_at.is_(None),
            Document.status.in_(REVIEWED_STATUSES),
        )
    ).all()

    groups: dict[str, dict] = {}
    overall = _new_bucket()

    for doc in docs:
        ext = db.scalars(
            select(Extraction)
            .where(Extraction.document_id == doc.id)
            .order_by(Extraction.created_at.desc())
            .limit(1)
        ).first()
        if ext is None:
            continue
        key = ext.document_type or "unknown"
        bucket = groups.setdefault(key, _new_bucket(document_type=key))

        fields = db.scalars(
            select(ExtractionField).where(ExtractionField.extraction_id == ext.id)
        ).all()
        for f in fields:
            machine = f.value
            corrected = f.corrected_value if f.corrected_value is not None else f.value
            machine_has = bool(_norm(machine))
            corrected_has = bool(_norm(corrected))
            if not machine_has and not corrected_has:
                continue  # empty in both -> not a measurable field

            for b in (bucket, overall):
                b["total_fields"] += 1
                if _norm(machine) == _norm(corrected):
                    b["exact_match"] += 1
                if not machine_has and corrected_has:
                    b["missing"] += 1
                elif machine_has and _norm(machine) != _norm(corrected):
                    b["incorrect"] += 1
                b["severity"][_severity(machine, corrected)] += 1

    def _finalize(b: dict) -> dict:
        total = b["total_fields"]
        b["exact_match_accuracy"] = round(b["exact_match"] / total, 4) if total else 0.0
        b["missing_rate"] = round(b["missing"] / total, 4) if total else 0.0
        b["incorrect_rate"] = round(b["incorrect"] / total, 4) if total else 0.0
        # Semantic accuracy: optional, stubbed (falls back to exact-match for now).
        b["semantic_accuracy"] = None
        return b

    return {
        "overall": _finalize(overall),
        "by_document_type": [_finalize(b) for b in groups.values()],
        "documents_considered": len(docs),
    }


def _new_bucket(document_type: str | None = None) -> dict:
    b: dict = {
        "total_fields": 0,
        "exact_match": 0,
        "missing": 0,
        "incorrect": 0,
        "severity": {"none": 0, "minor": 0, "major": 0},
    }
    if document_type is not None:
        b["document_type"] = document_type
    return b


@router.get("/reviewer-efficiency")
def reviewer_efficiency(
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    events = db.scalars(
        select(MetricsEvent).where(
            MetricsEvent.organization_id == ctx.organization_id,
            MetricsEvent.event_type == "document.review_time_seconds",
            MetricsEvent.value.is_not(None),
        )
    ).all()

    per_reviewer: dict[str, dict] = {}
    total_seconds = 0.0
    counted = 0
    for e in events:
        if e.value is None:
            continue
        total_seconds += e.value
        counted += 1
        r = per_reviewer.setdefault(e.actor, {"reviewer": e.actor, "documents": 0, "total_seconds": 0.0})
        r["documents"] += 1
        r["total_seconds"] += e.value

    reviewers = []
    for r in per_reviewer.values():
        r["avg_seconds_per_doc"] = round(r["total_seconds"] / r["documents"], 1) if r["documents"] else 0.0
        reviewers.append(r)
    reviewers.sort(key=lambda x: x["reviewer"])

    processing_events = db.scalars(
        select(MetricsEvent).where(
            MetricsEvent.organization_id == ctx.organization_id,
            MetricsEvent.event_type == "document.processing_time_ms",
            MetricsEvent.value.is_not(None),
        )
    ).all()
    proc_vals = [e.value for e in processing_events if e.value is not None]

    return {
        "documents_validated": counted,
        "avg_review_seconds": round(total_seconds / counted, 1) if counted else 0.0,
        "avg_processing_ms": round(sum(proc_vals) / len(proc_vals), 1) if proc_vals else 0.0,
        "reviewers": reviewers,
    }


@router.get("/extraction-quality")
def extraction_quality(
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Aggregate extraction quality metrics grouped by model and document type."""

    extractions = db.scalars(
        select(Extraction)
        .where(Extraction.organization_id == ctx.organization_id)
        .order_by(Extraction.created_at.desc())
    ).all()
    buckets: dict[tuple[str, str, str], dict] = {}

    for ext in extractions:
        key = (
            ext.model_version or ext.model or "unknown",
            ext.prompt_version or "unknown",
            ext.document_type or "unknown",
        )
        if key not in buckets:
            buckets[key] = {
                "model_version": key[0],
                "prompt_version": key[1],
                "document_type": key[2],
                "extractions": 0,
                "validated_documents": 0,
                "total_fields": 0,
                "confidence_sum": 0.0,
                "review_required_fields": 0,
                "correction_required_fields": 0,
                "corrected_fields": 0,
                "missed_fields": 0,
                "cost_usd": 0.0,
                "costed_extractions": 0,
                "total_corrections_logged": 0,
                "_doc_ids": set(),
            }
        b = buckets[key]
        b["extractions"] += 1
        b["_doc_ids"].add(ext.document_id)
        if ext.cost_usd is not None:
            b["cost_usd"] += ext.cost_usd
            b["costed_extractions"] += 1

        fields = db.scalars(
            select(ExtractionField).where(ExtractionField.extraction_id == ext.id)
        ).all()
        for f in fields:
            if f.is_manual or not f.value:
                # The model never produced it, so it has no confidence to average. Cleared again = not a miss.
                b["missed_fields"] += bool(f.corrected_value)
                continue
            b["total_fields"] += 1
            b["confidence_sum"] += f.confidence
            # Recomputed from confidence: the stored flags are cleared on confirmation.
            review, correction = field_routing_flags(f.confidence, bool(f.value))
            if review:
                b["review_required_fields"] += 1
            if correction:
                b["correction_required_fields"] += 1
            if f.is_corrected:
                b["corrected_fields"] += 1

    groups = []
    for b in buckets.values():
        doc_ids = list(b.pop("_doc_ids"))
        b["validated_documents"] = db.scalar(
            select(func.count(Document.id)).where(
                Document.id.in_(doc_ids),
                Document.status.in_(REVIEWED_STATUSES),
            )
        ) or 0
        b["total_corrections_logged"] = db.scalar(
            select(func.count(Correction.id)).where(Correction.document_id.in_(doc_ids))
        ) or 0
        total = b["total_fields"]
        b["avg_confidence"] = round(b["confidence_sum"] / total, 3) if total else 0.0
        b["correction_rate"] = round(b["corrected_fields"] / total, 3) if total else 0.0
        del b["confidence_sum"]
        costed = b["costed_extractions"]
        b["avg_cost_usd"] = round(b["cost_usd"] / costed, 6) if costed else None
        b["cost_usd"] = round(b["cost_usd"], 6)
        groups.append(b)

    groups.sort(key=lambda g: (g["model_version"], g["document_type"]))
    return {"groups": groups, "group_count": len(groups)}
