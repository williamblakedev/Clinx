from __future__ import annotations

import hashlib
import time
from collections import Counter

from . import audit
from .celery_app import celery
from .coding import service as coding
from .config import get_settings
from .constants import EXTRACTION_SCHEMA_VERSION, PROMPT_VERSION
from .db import SessionLocal
from .metrics_events import record_metric
from .models import (
    Document,
    DocumentStatus,
    Extraction,
    ExtractionField,
    Organization,
)
from .pipeline import extract as extract_mod
from .pipeline import llm as llm_mod
from .pipeline.classify import classify_document
from .pipeline.fewshot import build_few_shot_block
from .pipeline.flatten import FlatField, flatten
from .pipeline.providers.router import AttemptInfo, ModelRouter, resolve_chain
from .pipeline.review import scan_check
from .storage import get_object_bytes

settings = get_settings()


def _compute_idempotency_key(doc: Document, content_hash: str, model_label: str) -> str:
    raw = "|".join(
        [
            doc.id,
            content_hash,
            PROMPT_VERSION,
            EXTRACTION_SCHEMA_VERSION,
            model_label,
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:64]


def _source_boxes(result: extract_mod.ExtractionResult, f: FlatField) -> list[dict]:
    """The value's own place on the page, then the quote around it."""
    quote = result.boxes(f.char_start, f.char_end) if f.char_start is not None and f.char_end is not None else []
    value = result.boxes(*f.value_span) if f.value_span else []
    return [{**b, "kind": "value"} for b in value] + [{**b, "kind": "quote"} for b in quote[:12]]


def _run_totals(attempts: list[dict]) -> dict:
    """Tokens, cost and latency across every call, failed ones included. None when any answered call is unknown."""

    def total(key: str):
        values = [a[key] for a in attempts if a["outcome"] == "success"]
        return None if not values or None in values else sum(values)

    cost = total("cost_usd")
    return {
        "input_tokens": total("input_tokens"),
        "output_tokens": total("output_tokens"),
        "cost_usd": None if cost is None else round(cost, 6),
        "llm_latency_ms": round(sum(a["latency_ms"] for a in attempts), 1) if attempts else None,
    }


def _run_pipeline(document_id: str, *, reprocess: bool = False) -> dict:
    db = SessionLocal()
    started = time.perf_counter()
    attempts: list[dict] = []
    try:
        doc = db.get(Document, document_id)
        if doc is None:
            return {"status": "not_found", "document_id": document_id}

        org_id = doc.organization_id
        org = db.get(Organization, org_id) if org_id else None

        doc.status = DocumentStatus.PROCESSING
        doc.error = None
        audit.record(
            db,
            event_type="processing.started" if not reprocess else "processing.reprocess",
            action_type="process",
            organization_id=org_id,
            document_id=doc.id,
            payload={"object_key": doc.object_key, "reprocess": reprocess},
        )
        db.commit()

        doc.status = DocumentStatus.EXTRACTING_TEXT
        db.commit()

        pdf_bytes = get_object_bytes(doc.object_key)
        extraction_result = extract_mod.extract_text(pdf_bytes)
        doc.page_count = extraction_result.page_count
        full_text = extraction_result.full_text

        audit.record(
            db,
            event_type="text.extracted",
            action_type="process",
            organization_id=org_id,
            document_id=doc.id,
            payload={
                "page_count": extraction_result.page_count,
                "method": extraction_result.method,
                "chars": len(full_text),
                "pages_hybrid": sum(1 for p in extraction_result.pages if p.method == "hybrid"),
            },
        )
        db.commit()

        doc.status = DocumentStatus.EXTRACTING_STRUCTURED
        db.commit()

        document_type = classify_document(full_text)
        few_shot_block, few_shot_count = build_few_shot_block(db, org_id, document_type)

        # Resolve the model routing chain (per-document -> per-org -> global).
        # Stub mode calls no provider, so it must not require an API key.
        chain = (
            []
            if settings.llm_stub
            else resolve_chain(
                doc_provider=doc.llm_provider,
                doc_model=doc.llm_model,
                org_provider=org.llm_provider if org else None,
                org_model=org.llm_model if org else None,
            )
        )

        # Idempotency: if a prior run already produced an extraction for this
        # logical input, reuse it instead of duplicating work/rows.
        content_hash = hashlib.sha256(full_text.encode("utf-8")).hexdigest()[:32]
        primary_label = chain[0].label() if chain else "stub"
        idem_key = _compute_idempotency_key(doc, content_hash, primary_label)
        existing = (
            db.query(Extraction).filter(Extraction.idempotency_key == idem_key).first()
        )
        if existing is not None and not reprocess:
            doc.status = DocumentStatus.READY_FOR_REVIEW
            audit.record(
                db,
                event_type="extraction.idempotent_skip",
                action_type="process",
                organization_id=org_id,
                document_id=doc.id,
                payload={"idempotency_key": idem_key, "extraction_id": existing.id},
            )
            db.commit()
            return {
                "status": "completed",
                "document_id": doc.id,
                "idempotent": True,
                "extraction_id": existing.id,
            }

        def _on_attempt(info: AttemptInfo) -> None:
            attempts.append(
                {
                    "provider": info.provider,
                    "model": info.model,
                    "attempt": info.attempt,
                    "latency_ms": round(info.latency_ms, 1),
                    "outcome": info.outcome,
                    "error": info.error,
                    "answered_model": info.answered_model,
                    "input_tokens": info.input_tokens,
                    "output_tokens": info.output_tokens,
                    "cost_usd": info.cost_usd,
                }
            )

        router = ModelRouter(chain, on_attempt=_on_attempt) if not settings.llm_stub else None

        warnings: list[str] = []
        record, model_name, prompt_version, chunk_count = llm_mod.extract_clinical_record(
            full_text,
            document_type=document_type,
            few_shot_block=few_shot_block,
            router=router,
            scanned_pages=extraction_result.scanned_pages,
            scan_check=scan_check(extraction_result) if settings.ocr_second_read else None,
            warnings=warnings,
        )

        extraction = Extraction(
            organization_id=org_id,
            document_id=doc.id,
            idempotency_key=idem_key if not reprocess else None,
            model=primary_label,  # requested
            model_version=model_name[:128],  # answered
            prompt_version=prompt_version,
            extraction_schema_version=EXTRACTION_SCHEMA_VERSION,
            document_type=document_type,
            extraction_method=extraction_result.method,
            raw_text=full_text,
            structured_json=record.model_dump(),
            warnings=warnings,
            llm_calls=list(attempts),  # a copy, so adding the coding calls below is seen as a change
            **_run_totals(attempts),
        )
        db.add(extraction)
        db.flush()

        flat = flatten(record)
        fields: list[ExtractionField] = []
        review_count = correction_count = 0
        for f in flat:
            fields.append(
                ExtractionField(
                    extraction_id=extraction.id,
                    json_path=f.json_path,
                    label=f.label,
                    value=f.value,
                    corrected_value=f.value,
                    confidence=f.confidence,
                    source_page=f.source_page,
                    source_text=f.source_text,
                    char_start=f.char_start,
                    char_end=f.char_end,
                    review_required=f.review_required,
                    correction_required=f.correction_required,
                    issues=f.issues,
                    boxes=_source_boxes(extraction_result, f),
                    decision=f.decision,
                )
            )
            if f.review_required:
                review_count += 1
            if f.correction_required:
                correction_count += 1
        db.add_all(fields)

        coder = ModelRouter(chain, on_attempt=_on_attempt) if chain else None
        rows = coding.lab_rows(fields, full_text)
        coded = coding.code_rows(db, extraction, rows, coder and coder.extract, coder.model_label if coder else str)
        extraction.llm_calls = list(attempts)
        for name, total in _run_totals(attempts).items():
            setattr(extraction, name, total)

        elapsed_ms = (time.perf_counter() - started) * 1000
        doc.status = DocumentStatus.READY_FOR_REVIEW
        audit.record(
            db,
            event_type="extraction.completed",
            action_type="process",
            organization_id=org_id,
            document_id=doc.id,
            actor=model_name[:128],
            payload={
                "model": primary_label,
                "model_version": model_name,
                "prompt_version": prompt_version,
                "document_type": document_type,
                "field_count": len(flat),
                "codes": dict(Counter(c.status for c in coded)),
                "review_required_fields": review_count,
                "correction_required_fields": correction_count,
                "few_shot_count": few_shot_count,
                "chunk_count": chunk_count,
                "provider_attempts": attempts,
                "warnings": warnings,
                **_run_totals(attempts),
            },
        )
        if org_id:
            record_metric(
                db,
                organization_id=org_id,
                event_type="document.processing_time_ms",
                document_id=doc.id,
                value=round(elapsed_ms, 1),
                actor=model_name[:128],
                payload={"document_type": document_type, "field_count": len(flat)},
            )
            for a in attempts:
                record_metric(
                    db,
                    organization_id=org_id,
                    event_type="llm.attempt",
                    document_id=doc.id,
                    value=a["latency_ms"],
                    actor=a["provider"],
                    payload=a,
                )
        db.commit()
        return {
            "status": "completed",
            "document_id": doc.id,
            "fields": len(flat),
            "document_type": document_type,
            "few_shot_count": few_shot_count,
            "chunk_count": chunk_count,
            "processing_time_ms": round(elapsed_ms, 1),
        }

    except Exception as exc:  # noqa: BLE001
        db.rollback()
        doc = db.get(Document, document_id)
        if doc is not None:
            doc.status = DocumentStatus.FAILED
            doc.error = str(exc)
            audit.record(
                db,
                event_type="processing.failed",
                action_type="process",
                organization_id=doc.organization_id,
                document_id=doc.id,
                payload={"error": str(exc), "provider_attempts": attempts, **_run_totals(attempts)},
            )
            db.commit()
        # Re-raise so Celery's retry queue can take over (autoretry configured below).
        raise
    finally:
        db.close()


@celery.task(
    name="app.tasks.process_document",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=3,
    retry_backoff=True,
    retry_backoff_max=120,
    retry_jitter=True,
)
def process_document(self, document_id: str) -> dict:
    return _run_pipeline(document_id, reprocess=False)


@celery.task(
    name="app.tasks.reprocess_document",
    bind=True,
    autoretry_for=(Exception,),
    max_retries=3,
    retry_backoff=True,
    retry_backoff_max=120,
    retry_jitter=True,
)
def reprocess_document(self, document_id: str) -> dict:
    return _run_pipeline(document_id, reprocess=True)
