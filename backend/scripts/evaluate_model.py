"""Evaluate a model/provider against human-reviewed ground truth.

Runs the extraction pipeline over a holdout of reviewed documents and reports
field-level accuracy (exact-match, missing, incorrect, severity), plus silent error rate and
coverage, so a candidate model can be gated *before* deployment. Rows are matched by test, value
and date (see scoring.py), not by position. Use ``--limit`` to bound cost.

Example:
    python -m scripts.evaluate_model --provider anthropic --model claude-3-5-sonnet-latest --limit 10
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Document, DocumentStatus, Extraction, ExtractionField
from app.pipeline import llm as llm_mod
from app.pipeline.providers.router import ModelRouter, ProviderChoice
from app.pipeline.unflatten import fields_to_clinical_record
from scripts.scoring import score, summarise

REVIEWED_STATUSES = (
    DocumentStatus.VALIDATED,
    DocumentStatus.APPROVED,
    DocumentStatus.EXPORTED,
)

_WS = re.compile(r"\s+")
_NUM = re.compile(r"-?\d+(?:\.\d+)?")


def _norm(s: str | None) -> str:
    return _WS.sub(" ", (s or "").strip().lower())


def _severity(machine: str | None, corrected: str | None) -> str:
    nm, nc = _norm(machine), _norm(corrected)
    if nm == nc:
        return "none"
    mm = _NUM.search(nm)
    mc = _NUM.search(nc)
    if mm and mc and mm.group(0) == mc.group(0):
        return "minor"
    return "major"


def evaluate(provider: str, model: str, limit: int) -> dict:
    db = SessionLocal()
    bucket = {
        "documents": 0,
        "total_fields": 0,
        "exact_match": 0,
        "missing": 0,
        "incorrect": 0,
        "invented": 0,
        "severity": {"none": 0, "minor": 0, "major": 0},
    }
    documents = []
    try:
        extractions = db.scalars(
            select(Extraction)
            .join(Document, Document.id == Extraction.document_id)
            .where(Document.status.in_(REVIEWED_STATUSES), Document.deleted_at.is_(None))
            .order_by(Extraction.created_at.desc())
            .limit(limit)
        ).all()

        for ext in extractions:
            fields = db.scalars(
                select(ExtractionField).where(ExtractionField.extraction_id == ext.id)
            ).all()
            if not fields or not (ext.raw_text or "").strip():
                continue

            truth = fields_to_clinical_record(list(fields), use_corrected=True)

            router = ModelRouter([ProviderChoice(provider, model)])
            record, _, _, _ = llm_mod.extract_clinical_record(
                ext.raw_text, document_type=ext.document_type or "unknown", router=router
            )
            document = score(truth, record)
            documents.append(document)

            bucket["documents"] += 1
            for f in document.fields:
                if not _norm(f.truth):
                    bucket["invented"] += 1  # nothing to compare with, so not part of the accuracy total
                    continue
                bucket["total_fields"] += 1
                if _norm(f.got) == _norm(f.truth):
                    bucket["exact_match"] += 1
                elif not _norm(f.got):
                    bucket["missing"] += 1
                else:
                    bucket["incorrect"] += 1
                bucket["severity"][_severity(f.got, f.truth)] += 1
    finally:
        db.close()

    total = bucket["total_fields"]
    bucket["exact_match_accuracy"] = round(bucket["exact_match"] / total, 4) if total else 0.0
    bucket["missing_rate"] = round(bucket["missing"] / total, 4) if total else 0.0
    bucket["incorrect_rate"] = round(bucket["incorrect"] / total, 4) if total else 0.0
    bucket["measures"] = summarise(documents)
    return bucket


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate a model before deployment")
    parser.add_argument("--provider", default="anthropic")
    parser.add_argument("--model", default=None, help="Model id (defaults per provider)")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument(
        "--min-accuracy",
        type=float,
        default=None,
        help="Exit non-zero if exact-match accuracy is below this gate",
    )
    args = parser.parse_args()

    from app.pipeline.providers.router import default_model_for

    model = args.model or default_model_for(args.provider)
    result = evaluate(args.provider, model, args.limit)

    import json

    print(json.dumps({"provider": args.provider, "model": model, **result}, indent=2))

    if args.min_accuracy is not None and result["exact_match_accuracy"] < args.min_accuracy:
        print(
            f"FAIL: exact-match accuracy {result['exact_match_accuracy']} "
            f"< gate {args.min_accuracy}"
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
