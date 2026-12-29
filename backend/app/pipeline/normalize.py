"""Post-LLM normalization: filter noise, reclassify mislabeled rows, enrich demographics."""

from __future__ import annotations

import re

from ..schemas import ClinicalRecord, Demographics, FieldValue, Lab, Vital
from .evidence import add_issue, find_dates

_VITAL_KEYWORDS = (
    "heart rate",
    "hr",
    "pulse",
    "blood pressure",
    "bp",
    "systolic",
    "diastolic",
    "respiratory rate",
    "resp rate",
    "rr",
    "oxygen saturation",
    "spo2",
    "o2 sat",
    "o2 sats",
    "saturation",
    "temperature",
    "temp",
    "febrile",
    "fever",
)

_IMAGING_KEYWORDS = (
    "x-ray",
    "xray",
    "cxr",
    "ct",
    "mri",
    "ultrasound",
    "echo",
    "echocardiogram",
    "imaging",
)

_VITAL_RE = re.compile(rf"\b(?:{'|'.join(map(re.escape, _VITAL_KEYWORDS))})\b")
_HOURS_RE = re.compile(r"\d\s?hr\b")  # "Glucose 2 hr" is a timed sample, not a heart rate
_RESULT_RE = re.compile(r"\s*(?:[<>]?\s*-?\d|(?:not )?detected|positive|negative|reactive|non-reactive)", re.I)
_IMAGING_RE = re.compile(rf"\b(?:{'|'.join(map(re.escape, _IMAGING_KEYWORDS))})\b")

_MRN_RE = re.compile(
    r"\b(?:MRN|Medical Record(?: Number)?|Patient ID|Subject ID)[:\s#]+([A-Za-z0-9-]+)\b",
    re.I,
)
_AGE_RE = re.compile(r"\b(\d{1,3})[- ]?year[- ]?old\b", re.I)
_SEX_WOMAN_RE = re.compile(r"\b\d{1,3}[- ]?year[- ]?old\s+(?:woman|female)\b", re.I)
_SEX_MAN_RE = re.compile(r"\b\d{1,3}[- ]?year[- ]?old\s+(?:man|male)\b", re.I)


def _has_value(fv: FieldValue) -> bool:
    return fv.value is not None and str(fv.value).strip() != ""


def _canonical_vital_type(name: str | None) -> str:
    n = (name or "").lower().strip()
    if any(k in n for k in ("heart rate", "hr", "pulse")):
        return "heart_rate"
    if any(k in n for k in ("blood pressure", "bp", "systolic", "diastolic")):
        return "blood_pressure"
    if any(k in n for k in ("respiratory", "resp rate", " rr", "rr ")) or n == "rr":
        return "respiratory_rate"
    if any(k in n for k in ("oxygen", "spo2", "o2 sat", "saturation", "sat")):
        return "oxygen_saturation"
    if any(k in n for k in ("temperature", "temp", "febrile", "fever")):
        return "temperature"
    return n


def _normalize_measurement_value(value: str | None) -> str:
    if not value:
        return ""
    v = value.strip().lower()
    v = re.sub(r"\s+", "", v)
    v = re.sub(r"(\d)/(\d+)s\b", r"\1/\2", v)
    return v


def _is_vital_label(name: str | None) -> bool:
    # Whole words only: "ferritin" contains "rr" and "thrombin" contains "hr".
    n = (name or "").lower().replace("_", " ")
    n = _HOURS_RE.sub("", n)
    return bool(_VITAL_RE.search(n)) and "transferrin" not in n and "iron" not in n


def _is_imaging_label(name: str | None) -> bool:
    # Whole words only: "direct bilirubin" contains "ct ".
    return bool(_IMAGING_RE.search((name or "").lower()))


def _vital_has_data(v: Vital) -> bool:
    return _has_value(v.value) or (_has_value(v.type) and _has_value(v.unit))


def _lab_has_data(lab: Lab) -> bool:
    return _has_value(lab.value) or _has_value(lab.test_name)


def _guess(value: str, quote: str) -> FieldValue:
    # The text can be about a relative or carer, so a reviewer always checks it.
    return add_issue(FieldValue(value=value, confidence=0.92, source_text=quote), "pattern_match")


def _enrich_demographics(demo: Demographics, raw_text: str) -> Demographics:
    subject_id = demo.subject_id
    age = demo.age
    sex = demo.sex

    if not _has_value(subject_id):
        m = _MRN_RE.search(raw_text)
        if m:
            subject_id = _guess(m.group(1), m.group(0))

    if not _has_value(age):
        m = _AGE_RE.search(raw_text)
        if m:
            age = _guess(m.group(1), m.group(0))

    if not _has_value(sex):
        m = _SEX_WOMAN_RE.search(raw_text)
        if m:
            sex = _guess("Female", m.group(0))
        else:
            m = _SEX_MAN_RE.search(raw_text)
            if m:
                sex = _guess("Male", m.group(0))

    return Demographics(subject_id=subject_id, age=age, sex=sex, date_of_birth=demo.date_of_birth)


def _lab_to_vital(lab: Lab) -> Vital | None:
    """Convert a mislabeled vital-as-lab row into a Vital, when possible."""
    if not _is_vital_label(lab.test_name.value):
        return None
    return Vital(
        type=lab.test_name,
        value=lab.value,
        unit=lab.unit,
        date=lab.date,
    )


def normalize_clinical_record(record: ClinicalRecord, raw_text: str) -> ClinicalRecord:
    """Clean LLM output before dedupe and validation."""
    demo = _enrich_demographics(record.demographics, raw_text)

    vitals: list[Vital] = [v for v in record.vitals if _vital_has_data(v)]
    labs: list[Lab] = []

    seen_vital_keys = {vital_dedupe_key(v) for v in vitals if _has_value(v.value)}

    for lab in record.labs:
        if not _lab_has_data(lab):
            continue
        name = lab.test_name.value or ""
        # "Chlamydia (CT) PCR: Positive" is a lab: only drop text that has no result in it.
        if _is_imaging_label(name) and not _RESULT_RE.match(lab.value.value or ""):
            continue
        if _is_vital_label(name):
            converted = _lab_to_vital(lab)
            if converted is None:
                continue
            key = vital_dedupe_key(converted)
            if key in seen_vital_keys:
                continue
            seen_vital_keys.add(key)
            vitals.append(converted)
            continue
        labs.append(lab)

    return ClinicalRecord(demographics=demo, vitals=vitals, labs=labs)


def _date_key(fv: FieldValue) -> str:
    dates = find_dates(fv.value or "")
    return min(dates[0][1], default="") if dates else (fv.value or "").strip().lower()


def vital_dedupe_key(v: Vital) -> tuple[str, str, int | None, str]:
    return (
        _canonical_vital_type(v.type.value),
        _normalize_measurement_value(v.value.value),
        v.value.source_page if v.value.value_start is None else v.value.value_start,
        _date_key(v.date),  # the same reading on two dates is two results
    )


def lab_dedupe_key(lab: Lab) -> tuple[str, str, int | None, str]:
    return (
        (lab.test_name.value or "").lower().strip(),
        _normalize_measurement_value(lab.value.value),
        lab.value.source_page if lab.value.value_start is None else lab.value.value_start,
        _date_key(lab.date),
    )
