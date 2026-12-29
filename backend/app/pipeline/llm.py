"""Clinical extraction orchestration with section fallback, chunking, and validation."""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import ValidationError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..constants import PROMPT_VERSION, SECTION_FIRST_TYPES
from ..schemas import ClinicalRecord, Demographics, FieldValue, Lab, Vital
from .chunk import chunk_document_text
from .prompts.templates import build_user_prompt
from .providers.router import AllProvidersFailed, ModelRouter, ProviderChoice, resolve_chain
from .normalize import lab_dedupe_key, normalize_clinical_record, vital_dedupe_key
from .evidence import add_issue, check_record, find_instructions, same_date
from .validate_fields import validate_clinical_record

settings = get_settings()

SectionName = Literal["full", "demographics", "vitals", "labs"]


def _extract_json(raw: str) -> dict:
    raw = raw.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
    if fenced:
        raw = fenced.group(1)
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object found in LLM response")
    return json.loads(raw[start : end + 1])


def _drop_model_extras(data):
    """Positions and issues are worked out in evidence.py. A model's own must not get through."""
    if isinstance(data, dict):
        return {k: _drop_model_extras(v) for k, v in data.items() if k not in ("char_start", "char_end", "issues", "value_start")}
    return [_drop_model_extras(v) for v in data] if isinstance(data, list) else data


def _validate_section(data: dict, section: SectionName) -> dict:
    if section == "full":
        return ClinicalRecord.model_validate(data).model_dump()
    if section == "demographics":
        return {
            "demographics": Demographics.model_validate(
                data.get("demographics", data)
            ).model_dump()
        }
    if section == "vitals":
        vitals = [Vital.model_validate(v) for v in data.get("vitals", [])]
        return {"vitals": [v.model_dump() for v in vitals]}
    if section == "labs":
        labs = [Lab.model_validate(l) for l in data.get("labs", [])]
        return {"labs": [l.model_dump() for l in labs]}
    raise ValueError(f"Unknown section: {section}")


def _call_model(
    router: ModelRouter | None,
    document_text: str,
    document_type: str,
    section: SectionName,
    *,
    few_shot_block: str = "",
) -> str:
    if settings.llm_stub:
        from .providers.stub_provider import call_stub

        return call_stub(document_text, document_type, section)

    user_content = build_user_prompt(
        document_text, document_type, section, few_shot_block=few_shot_block
    )
    assert router is not None
    return router.extract(user_content)


def _extract_section(
    router: ModelRouter | None,
    document_text: str,
    document_type: str,
    section: SectionName,
    *,
    few_shot_block: str = "",
    max_attempts: int = 2,
) -> dict:
    last_error: Exception | None = None
    for _ in range(max_attempts):
        try:
            raw = _call_model(
                router,
                document_text,
                document_type,
                section,
                few_shot_block=few_shot_block,
            )
            data = _drop_model_extras(_extract_json(raw))
            return _validate_section(data, section)
        except (ValueError, ValidationError, json.JSONDecodeError) as exc:
            last_error = exc
    raise RuntimeError(f"Section '{section}' extraction failed: {last_error}")


def _same_detail(name: str, a: str, b: str) -> bool:
    if name == "date_of_birth" and same_date(a, b):
        return True
    a, b = a.strip().casefold(), b.strip().casefold()
    return a[:1] == b[:1] if name == "sex" else a == b


def _merge_demographics(found: list[Demographics]) -> Demographics:
    """Patient details can be on any page: keep the first of each, and flag it if a later page disagrees."""
    merged: dict[str, FieldValue] = {}
    for name in Demographics.model_fields:
        values = [fv for d in found if ((fv := getattr(d, name)).value or "").strip()]
        if not values:
            continue
        first = values[0]
        if any(not _same_detail(name, first.value, other.value) for other in values[1:]):
            first = add_issue(first, "conflicting_values")
        merged[name] = first
    return Demographics(**merged)


def _merge_sections(parts: list[dict]) -> ClinicalRecord:
    merged: dict = {"demographics": {}, "vitals": [], "labs": []}
    for part in parts:
        if "demographics" in part and part["demographics"]:
            merged["demographics"] = part["demographics"]
        if "vitals" in part:
            merged["vitals"].extend(part["vitals"])
        if "labs" in part:
            merged["labs"].extend(part["labs"])
    if not merged["demographics"]:
        merged["demographics"] = Demographics().model_dump()
    return ClinicalRecord.model_validate(merged)


def _dedupe_vitals(vitals: list[Vital]) -> list[Vital]:
    seen: set[tuple] = set()
    out: list[Vital] = []
    for v in vitals:
        key = vital_dedupe_key(v)
        if not v.value.value:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(v)
    return out


def _dedupe_labs(labs: list[Lab]) -> list[Lab]:
    seen: set[tuple] = set()
    out: list[Lab] = []
    for lab in labs:
        key = lab_dedupe_key(lab)
        if not lab.value.value and not lab.test_name.value:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(lab)
    return out


def _dedupe_record(record: ClinicalRecord) -> ClinicalRecord:
    return ClinicalRecord(
        demographics=record.demographics,
        vitals=_dedupe_vitals(record.vitals),
        labs=_dedupe_labs(record.labs),
    )


def _use_section_first(document_type: str, text_len: int) -> bool:
    strategy = settings.llm_extraction_strategy.lower()
    if strategy == "section_first":
        return True
    if strategy == "full_first":
        return False
    return document_type in SECTION_FIRST_TYPES or text_len > settings.llm_chunk_max_chars


def _extract_sections_for_text(
    router: ModelRouter | None,
    document_text: str,
    document_type: str,
    *,
    few_shot_block: str = "",
    warnings: list[str] | None = None,
    part_label: str = "",
) -> ClinicalRecord:
    sections: list[SectionName] = ["demographics", "vitals", "labs"]
    parts: list[dict] = []
    for section in sections:
        try:
            parts.append(
                _extract_section(
                    router,
                    document_text,
                    document_type,
                    section,
                    few_shot_block=few_shot_block,
                )
            )
        except RuntimeError as exc:
            if isinstance(exc, AllProvidersFailed):
                raise
            if warnings is not None:
                # The section stays empty, so say so: nothing else shows that results may be missing.
                warnings.append(f"The {section} section{part_label} could not be read. Check the document for missing values.")
            if section == "demographics":
                parts.append({"demographics": Demographics().model_dump()})
            elif section == "vitals":
                parts.append({"vitals": []})
            else:
                parts.append({"labs": []})
    return _merge_sections(parts)


def _extract_full_with_fallback(
    router: ModelRouter | None,
    document_text: str,
    document_type: str,
    *,
    few_shot_block: str = "",
    warnings: list[str] | None = None,
) -> ClinicalRecord:
    try:
        part = _extract_section(
            router, document_text, document_type, "full", few_shot_block=few_shot_block
        )
        return ClinicalRecord.model_validate(part)
    except RuntimeError as exc:
        if isinstance(exc, AllProvidersFailed):
            raise
        return _extract_sections_for_text(
            router, document_text, document_type, few_shot_block=few_shot_block, warnings=warnings
        )


def extract_clinical_record(
    document_text: str,
    document_type: str = "unknown",
    *,
    few_shot_block: str = "",
    router: ModelRouter | None = None,
    warnings: list[str] | None = None,
    scanned_pages: set[int] = frozenset(),
    scan_check=None,
) -> tuple[ClinicalRecord, str, str, int]:
    """Extract structured clinical data from document text.

    Returns (record, model_identifier, prompt_version, chunk_count). When not
    running the stub, a ModelRouter must be supplied (it carries the resolved
    provider chain + retry/fallback behaviour). Document-level problems that no
    single field can show are appended to ``warnings``.
    """
    warnings = warnings if warnings is not None else []
    if find_instructions(document_text):
        warnings.append(
            "This document contains text that looks like instructions to an AI. "
            "Check every value against the source, including results that may have been left out."
        )
    if router is None and not settings.llm_stub:
        router = ModelRouter(resolve_chain())

    chunks = chunk_document_text(document_text, settings.llm_chunk_max_chars)
    section_first = _use_section_first(document_type, len(document_text))

    if len(chunks) == 1:
        if section_first:
            record = _extract_sections_for_text(
                router, document_text, document_type, few_shot_block=few_shot_block, warnings=warnings
            )
        else:
            record = _extract_full_with_fallback(
                router, document_text, document_type, few_shot_block=few_shot_block, warnings=warnings
            )
    else:
        parts = [
            _extract_sections_for_text(
                router,
                chunk,
                document_type,
                few_shot_block=few_shot_block if i == 0 else "",
                warnings=warnings,
                part_label=f" in part {i + 1} of {len(chunks)}",
            )
            for i, chunk in enumerate(chunks)
        ]
        record = ClinicalRecord(
            demographics=_merge_demographics([p.demographics for p in parts]),
            vitals=[v for p in parts for v in p.vitals],
            labs=[lab for p in parts for lab in p.labs],
        )

    if settings.llm_stub:
        model_name = "stub"
    elif router is not None:
        model_name = router.model_label()
    else:
        model_name = f"{settings.llm_provider}:{settings.llm_model}"

    record = normalize_clinical_record(record, document_text)
    record = check_record(record, document_text, scanned_pages=scanned_pages, scan_check=scan_check)
    record = _dedupe_record(record)  # after the check, which works out the real page of each row
    record = validate_clinical_record(record)
    return record, model_name, PROMPT_VERSION, len(chunks)
