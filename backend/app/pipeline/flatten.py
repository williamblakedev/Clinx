"""Flatten a ClinicalRecord into addressable rows with source spans."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..schemas import ClinicalRecord, FieldValue, field_routing_flags


@dataclass
class FlatField:
    json_path: str
    label: str
    value: str | None
    confidence: float
    source_page: int | None
    source_text: str | None
    char_start: int | None
    char_end: int | None
    review_required: bool
    correction_required: bool
    issues: list[str] = field(default_factory=list)
    value_span: tuple[int, int] | None = None  # where the value itself is in the text, inside its quote
    decision: dict = field(default_factory=dict)  # why it skips review or doesn't


def _emit(path: str, label: str, fv: FieldValue) -> FlatField | None:
    # An empty field is left out, unless a value should be there and a reviewer has to look for it.
    if not fv.value and "no_value" not in fv.issues:
        return None
    review, correction = field_routing_flags(fv.confidence, True)
    return FlatField(
        json_path=path,
        label=label,
        value=fv.value,
        confidence=fv.confidence,
        source_page=fv.source_page,
        source_text=fv.source_text,
        char_start=fv.char_start,
        char_end=fv.char_end,
        review_required=review,
        correction_required=correction,
        issues=fv.issues,
        value_span=fv.value_span,
        decision={**fv.decision, "skips_review": not review},
    )


def flatten(record: ClinicalRecord) -> list[FlatField]:
    fields: list[FlatField] = []

    demo = record.demographics
    for path, label, fv in (
        ("demographics.subject_id", "Subject ID", demo.subject_id),
        ("demographics.age", "Age", demo.age),
        ("demographics.sex", "Sex", demo.sex),
        ("demographics.date_of_birth", "Date of Birth", demo.date_of_birth),
    ):
        row = _emit(path, label, fv)
        if row is not None:
            fields.append(row)

    for i, v in enumerate(record.vitals):
        for suffix, label, fv in (
            ("type", f"Vital {i + 1} - Type", v.type),
            ("value", f"Vital {i + 1} - Value", v.value),
            ("unit", f"Vital {i + 1} - Unit", v.unit),
            ("date", f"Vital {i + 1} - Date", v.date),
        ):
            row = _emit(f"vitals[{i}].{suffix}", label, fv)
            if row is not None:
                fields.append(row)

    for i, lab in enumerate(record.labs):
        for suffix, label, fv in (
            ("test_name", f"Lab {i + 1} - Test", lab.test_name),
            ("value", f"Lab {i + 1} - Value", lab.value),
            ("unit", f"Lab {i + 1} - Unit", lab.unit),
            ("reference_range", f"Lab {i + 1} - Reference Range", lab.reference_range),
            ("date", f"Lab {i + 1} - Date", lab.date),
        ):
            row = _emit(f"labs[{i}].{suffix}", label, fv)
            if row is not None:
                fields.append(row)

    return fields
