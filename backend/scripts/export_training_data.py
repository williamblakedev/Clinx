"""Export validated documents as JSONL for LoRA fine-tuning."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Allow running as script from repo root or backend/
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.constants import EXTRACTION_SCHEMA_VERSION
from app.db import SessionLocal
from app.models import Document, DocumentStatus, Extraction, ExtractionField
from app.pipeline.prompts.templates import SYSTEM_PROMPT, build_user_prompt
from app.pipeline.unflatten import fields_to_clinical_record, model_output

# Statuses that represent human-reviewed ground truth.
REVIEWED_STATUSES = (
    DocumentStatus.VALIDATED,
    DocumentStatus.APPROVED,
    DocumentStatus.EXPORTED,
)


def _field_records(fields: list[ExtractionField]) -> list[dict]:
    """Per-field training signal: raw extraction, corrected value, source spans."""
    out = []
    for f in fields:
        out.append(
            {
                "json_path": f.json_path,
                "label": f.label,
                "raw_value": f.value,
                "corrected_value": f.corrected_value,
                "is_corrected": f.is_corrected,
                "confidence": f.confidence,
                "source_page": f.source_page,
                "source_text": f.source_text,
                "char_start": f.char_start,
                "char_end": f.char_end,
            }
        )
    return out


def export_jsonl(output_path: Path) -> int:
    db = SessionLocal()
    count = 0
    try:
        extractions = db.scalars(
            select(Extraction)
            .join(Document, Document.id == Extraction.document_id)
            .where(Document.status.in_(REVIEWED_STATUSES), Document.deleted_at.is_(None))
            .order_by(Extraction.created_at.asc())
        ).all()

        with output_path.open("w", encoding="utf-8") as out:
            for ext in extractions:
                fields = db.scalars(
                    select(ExtractionField).where(
                        ExtractionField.extraction_id == ext.id
                    )
                ).all()
                if not fields or not (ext.raw_text or "").strip():
                    continue

                record = fields_to_clinical_record(fields, use_corrected=True)
                raw_record = fields_to_clinical_record(fields, use_corrected=False)
                doc_type = ext.document_type or "unknown"
                user_content = build_user_prompt(
                    ext.raw_text, doc_type, "full", few_shot_block=""
                )
                row = {
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_content},
                        {
                            "role": "assistant",
                            "content": json.dumps(model_output(record), ensure_ascii=False),
                        },
                    ],
                    "document_id": ext.document_id,
                    "document_type": doc_type,
                    "model_version": ext.model_version,
                    "prompt_version": ext.prompt_version,
                    "extraction_schema_version": ext.extraction_schema_version
                    or EXTRACTION_SCHEMA_VERSION,
                    # Data-flywheel signal: machine output vs. human-corrected truth.
                    "raw_extraction": raw_record.model_dump(),
                    "corrected_extraction": record.model_dump(),
                    "fields": _field_records(list(fields)),
                }
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                count += 1
    finally:
        db.close()

    return count


def main() -> None:
    parser = argparse.ArgumentParser(description="Export Clinx training data")
    parser.add_argument(
        "-o",
        "--output",
        default="training/data/clinx_train.jsonl",
        help="Output path",
    )
    parser.add_argument(
        "--format",
        choices=["jsonl"],
        default="jsonl",
        help="Output format (jsonl)",
    )
    args = parser.parse_args()
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    n = export_jsonl(out)
    print(f"Exported {n} reviewed examples ({args.format}) to {out}")


if __name__ == "__main__":
    main()
