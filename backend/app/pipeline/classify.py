"""Heuristic document-type classifier for LLM conditioning."""

from __future__ import annotations

DocumentType = str  # lab_report | discharge_summary | patient_report | unknown

_LAB_KEYWORDS = (
    "laboratory",
    "lab results",
    "lab result",
    "haemoglobin",
    "hemoglobin",
    "glucose",
    "creatinine",
    "wbc",
    "white blood cell",
    "reference range",
    "specimen",
    "pathology",
)

_DISCHARGE_KEYWORDS = (
    "discharge summary",
    "discharge date",
    "admission date",
    "discharged",
    "hospital course",
    "principal diagnosis",
    "admitted",
    "discharge medications",
)

_PATIENT_REPORT_KEYWORDS = (
    "progress note",
    "clinical note",
    "patient report",
    "assessment and plan",
    "assessment:",
    "plan:",
    "history of present illness",
    "hpi",
    "chief complaint",
    "subjective",
    "objective",
)


def classify_document(text: str) -> DocumentType:
    lower = text.lower()
    lab_score = sum(1 for k in _LAB_KEYWORDS if k in lower)
    discharge_score = sum(1 for k in _DISCHARGE_KEYWORDS if k in lower)
    patient_score = sum(1 for k in _PATIENT_REPORT_KEYWORDS if k in lower)

    scores = {
        "lab_report": lab_score,
        "discharge_summary": discharge_score,
        "patient_report": patient_score,
    }
    best = max(scores, key=scores.get)
    if scores[best] >= 2:
        return best
    if scores[best] == 1:
        return best
    return "unknown"
