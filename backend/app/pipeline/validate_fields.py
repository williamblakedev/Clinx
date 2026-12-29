"""Post-LLM plausibility checks on dates and vitals. evidence.py checks values against their quotes."""

from __future__ import annotations

import re

from ..constants import REVIEW_CONFIDENCE_THRESHOLD
from ..schemas import ClinicalRecord, Demographics, FieldValue, Lab, Vital

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DATE_RE = re.compile(
    r"^(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"
    r"|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}"
    r"|(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])"  # 19680314
    rf"|\d{{1,2}}(?:st|nd|rd|th)?[\s-]*{_MONTH},?[\s-]*(?:\d{{4}}|\d{{2}})"  # 14 March 1968, 14MAR68
    rf"|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})$",  # March 14, 1968
    re.I,
)
_YEAR_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_NUMERIC_RE = re.compile(r"^-?\d+(\.\d+)?$")
_BP_RE = re.compile(r"^\d+(\.\d+)?/\d+(\.\d+)?s?$")
_RANGE_RE = re.compile(r"^\d+(\.\d+)?-\d+(\.\d+)?$")
_COMPARISON_RE = re.compile(r"^[><≥≤]=?\s*\d+(\.\d+)?$")


def _downgrade(fv: FieldValue, amount: float = 0.3) -> FieldValue:
    return fv.model_copy(update={"confidence": max(0.0, fv.confidence - amount)})


def _is_plausible_vital_value(value: str) -> bool:
    v = value.strip().replace(",", "")
    if _NUMERIC_RE.match(v):
        return True
    if _BP_RE.match(v):
        return True
    if _RANGE_RE.match(v):
        return True
    if _COMPARISON_RE.match(v):
        return True
    return False


def _validate_fv(fv: FieldValue, *, is_date: bool = False, is_numeric: bool = False) -> FieldValue:
    if fv.value is None or fv.value == "":
        return fv

    updated = fv
    if is_date:
        if not _DATE_RE.match(fv.value.strip()):
            if _YEAR_RE.search(fv.value):
                # Looks like a date in a format we don't know: let a reviewer decide.
                updated = _downgrade(updated, 0.3)
                return updated.model_copy(
                    update={"confidence": min(updated.confidence, REVIEW_CONFIDENCE_THRESHOLD - 0.01)}
                )
            return FieldValue()  # narrative timing such as "day 1"
        return updated

    if is_numeric and not _NUMERIC_RE.match(fv.value.strip().replace(",", "")):
        updated = _downgrade(updated, 0.2)

    return updated


def _validate_vital_value(vital_type: str, fv: FieldValue) -> FieldValue:
    fv = _validate_fv(fv)
    if fv.value is None:
        return fv
    if not _is_plausible_vital_value(fv.value):
        fv = _downgrade(fv, 0.15)
    try:
        val = float(fv.value.replace(",", ""))
    except ValueError:
        return fv

    vtype = (vital_type or "").lower()
    if "heart rate" in vtype or vtype in ("hr", "pulse"):
        if val > 250 or val < 20:
            return _downgrade(fv, 0.4)
    if "blood pressure" in vtype:
        if "/" in fv.value:
            parts = fv.value.split("/")
            if len(parts) == 2:
                try:
                    sys_v, dia_v = float(parts[0]), float(parts[1])
                    if sys_v > 300 or dia_v > 200 or sys_v < 50:
                        return _downgrade(fv, 0.4)
                except ValueError:
                    pass
    return fv


def validate_clinical_record(record: ClinicalRecord) -> ClinicalRecord:
    """Apply post-LLM checks and downgrade confidence where a value is implausible."""
    demo = record.demographics
    demo = Demographics(
        subject_id=_validate_fv(demo.subject_id),
        age=_validate_fv(demo.age, is_numeric=True),
        sex=_validate_fv(demo.sex),
        date_of_birth=_validate_fv(demo.date_of_birth, is_date=True),
    )

    vitals: list[Vital] = []
    for v in record.vitals:
        vtype = v.type.value or ""
        vitals.append(
            Vital(
                type=_validate_fv(v.type),
                value=_validate_vital_value(vtype, v.value),
                unit=_validate_fv(v.unit),
                date=_validate_fv(v.date, is_date=True),
            )
        )

    labs: list[Lab] = []
    for lab in record.labs:
        labs.append(
            Lab(
                test_name=_validate_fv(lab.test_name),
                value=_validate_fv(lab.value),
                unit=_validate_fv(lab.unit),
                reference_range=_validate_fv(lab.reference_range),
                date=_validate_fv(lab.date, is_date=True),
            )
        )

    return ClinicalRecord(demographics=demo, vitals=vitals, labs=labs)
