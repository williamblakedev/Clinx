"""Dynamic few-shot examples from validated documents."""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Document, DocumentStatus, Extraction, ExtractionField
from ..schemas import ClinicalRecord
from .unflatten import fields_to_clinical_record, model_output

settings = get_settings()
MAX_EXAMPLE_TEXT_CHARS = 2500
MAX_EXAMPLE_JSON_CHARS = 2000


def _latest_validated_extraction(
    db: Session, organization_id: str, document_type: str, limit: int
) -> list[tuple[str, ClinicalRecord]]:
    """Return (raw_text, gold record) pairs from one organization's validated documents."""
    rows = db.scalars(
        select(Extraction)
        .join(Document, Document.id == Extraction.document_id)
        .where(
            # Examples contain patient text: never share them across tenants.
            Document.organization_id == organization_id,
            Document.deleted_at.is_(None),
            Document.status == DocumentStatus.VALIDATED,
            Extraction.document_type == document_type,
        )
        .order_by(Extraction.created_at.desc())
        .limit(limit * 2)
    ).all()

    examples: list[tuple[str, ClinicalRecord]] = []
    for ext in rows:
        if len(examples) >= limit:
            break
        field_rows = db.scalars(
            select(ExtractionField).where(ExtractionField.extraction_id == ext.id)
        ).all()
        if not field_rows:
            continue
        record = fields_to_clinical_record(field_rows, use_corrected=True)
        text = (ext.raw_text or "")[:MAX_EXAMPLE_TEXT_CHARS]
        if text.strip():
            examples.append((text, record))
    return examples


def build_few_shot_block(
    db: Session, organization_id: str, document_type: str
) -> tuple[str, int]:
    """Build a few-shot prompt block; returns (block, count)."""
    count = settings.few_shot_example_count
    if count <= 0 or not organization_id:
        return "", 0

    examples = _latest_validated_extraction(db, organization_id, document_type, count)
    if not examples:
        return "", 0

    parts = ["Here are validated extraction examples for this document type:"]
    for i, (text, record) in enumerate(examples, 1):
        gold = json.dumps(model_output(record), ensure_ascii=False)
        if len(gold) > MAX_EXAMPLE_JSON_CHARS:
            gold = gold[:MAX_EXAMPLE_JSON_CHARS] + "..."
        parts.append(
            f"EXAMPLE {i} (document type: {document_type}):\n"
            f"Input text:\n\"\"\"\n{text}\n\"\"\"\n"
            f"Expected JSON output:\n{gold}"
        )
    return "\n\n".join(parts), len(examples)
