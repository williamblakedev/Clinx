"""Rebuild ClinicalRecord from flat extraction field rows."""

from __future__ import annotations

from ..models import ExtractionField
from ..schemas import ClinicalRecord, Demographics, FieldValue, Lab, Vital


def model_output(record: ClinicalRecord) -> dict:
    """The record as a model should write it: without the positions and issues that code adds."""

    def field(fv: FieldValue) -> dict:
        return fv.model_dump(exclude={"char_start", "char_end", "issues", "value_start"})

    def row(item) -> dict:
        return {name: field(getattr(item, name)) for name in type(item).model_fields}

    return {"demographics": row(record.demographics), "vitals": [row(v) for v in record.vitals],
            "labs": [row(lab) for lab in record.labs]}


def _fv(
    rows: dict[str, ExtractionField], path: str, *, use_corrected: bool
) -> FieldValue:
    row = rows.get(path)
    if row is None:
        return FieldValue()
    val = row.corrected_value if use_corrected else row.value
    return FieldValue(
        value=val,
        confidence=row.confidence,
        source_page=row.source_page,
        source_text=row.source_text,
        char_start=row.char_start,
        char_end=row.char_end,
        issues=row.issues or [],
    )


def lab_row_paths(field_rows: list[ExtractionField]) -> list[str]:
    """The path of each lab in ``fields_to_clinical_record(...).labs``, in the same order."""
    filled = {r.json_path.split(".")[0] for r in field_rows if r.json_path.startswith("labs[") and r.corrected_value}
    return sorted(filled, key=lambda p: int(p[5:-1]))


def fields_to_clinical_record(
    field_rows: list[ExtractionField],
    *,
    use_corrected: bool = True,
) -> ClinicalRecord:
    rows = {r.json_path: r for r in field_rows}

    demo = Demographics(
        subject_id=_fv(rows, "demographics.subject_id", use_corrected=use_corrected),
        age=_fv(rows, "demographics.age", use_corrected=use_corrected),
        sex=_fv(rows, "demographics.sex", use_corrected=use_corrected),
        date_of_birth=_fv(rows, "demographics.date_of_birth", use_corrected=use_corrected),
    )

    vitals: list[Vital] = []
    labs: list[Lab] = []

    vital_indices = sorted(
        {int(p.split("[")[1].split("]")[0]) for p in rows if p.startswith("vitals[")}
    )
    for i in vital_indices:
        prefix = f"vitals[{i}]"
        vitals.append(
            Vital(
                type=_fv(rows, f"{prefix}.type", use_corrected=use_corrected),
                value=_fv(rows, f"{prefix}.value", use_corrected=use_corrected),
                unit=_fv(rows, f"{prefix}.unit", use_corrected=use_corrected),
                date=_fv(rows, f"{prefix}.date", use_corrected=use_corrected),
            )
        )

    lab_indices = sorted(
        {int(p.split("[")[1].split("]")[0]) for p in rows if p.startswith("labs[")}
    )
    for i in lab_indices:
        prefix = f"labs[{i}]"
        labs.append(
            Lab(
                test_name=_fv(rows, f"{prefix}.test_name", use_corrected=use_corrected),
                value=_fv(rows, f"{prefix}.value", use_corrected=use_corrected),
                unit=_fv(rows, f"{prefix}.unit", use_corrected=use_corrected),
                reference_range=_fv(
                    rows, f"{prefix}.reference_range", use_corrected=use_corrected
                ),
                date=_fv(rows, f"{prefix}.date", use_corrected=use_corrected),
            )
        )

    # A row whose every value was cleared (say, one added by mistake) is not a result.
    vitals = [v for v in vitals if any(getattr(v, f).value for f in Vital.model_fields)]
    labs = [lab for lab in labs if any(getattr(lab, f).value for f in Lab.model_fields)]
    return ClinicalRecord(demographics=demo, vitals=vitals, labs=labs)
