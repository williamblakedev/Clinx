"""Deterministic regex extraction for credential-free demos."""

from __future__ import annotations

import json
import re
from typing import Literal

SectionName = Literal["full", "demographics", "vitals", "labs"]


def _field_from_match(m: re.Match[str], conf: float, page: int = 1) -> dict:
    return {
        "value": m.group(1).strip(),
        "confidence": conf,
        "source_page": page,
        "source_text": m.group(0).strip(),
        "char_start": m.start(),
        "char_end": m.end(),
    }


def _empty_field() -> dict:
    return {
        "value": None,
        "confidence": 0.0,
        "source_page": None,
        "source_text": None,
        "char_start": None,
        "char_end": None,
    }


def call_stub(document_text: str, document_type: str, section: SectionName) -> str:
    def grab(pattern: str, conf: float = 0.6) -> dict:
        m = re.search(pattern, document_text, re.IGNORECASE)
        if not m:
            return _empty_field()
        return _field_from_match(m, conf)

    full = {
        "demographics": {
            "subject_id": grab(r"subject\s*(?:id|number)\s*[:#]?\s*([A-Za-z0-9\-]+)"),
            "age": grab(r"\bage\b\s*[:#]?\s*(\d{1,3})\b"),
            "sex": grab(r"\bsex\b\s*[:#]?\s*(male|female|m|f)\b"),
            "date_of_birth": grab(
                r"(?:dob|date of birth)\s*[:#]?\s*([0-9]{1,4}[-/][0-9]{1,2}[-/][0-9]{1,4})",
                0.5,
            ),
        },
        "vitals": [],
        "labs": [],
    }

    bp = re.search(r"blood pressure\s*[:#]?\s*([0-9]{2,3}/[0-9]{2,3})", document_text, re.I)
    if bp:
        full["vitals"].append(
            {
                "type": {
                    "value": "Blood Pressure",
                    "confidence": 0.6,
                    "source_page": 1,
                    "source_text": "Blood Pressure",
                    "char_start": None,
                    "char_end": None,
                },
                "value": _field_from_match(bp, 0.55),
                "unit": {
                    "value": "mmHg",
                    "confidence": 0.5,
                    "source_page": 1,
                    "source_text": "mmHg",
                    "char_start": None,
                    "char_end": None,
                },
                "date": _empty_field(),
            }
        )

    hr = re.search(r"heart rate\s*[:#]?\s*([0-9]{2,3})", document_text, re.I)
    if hr:
        full["vitals"].append(
            {
                "type": {
                    "value": "Heart Rate",
                    "confidence": 0.6,
                    "source_page": 1,
                    "source_text": "Heart Rate",
                    "char_start": None,
                    "char_end": None,
                },
                "value": _field_from_match(hr, 0.55),
                "unit": {
                    "value": "bpm",
                    "confidence": 0.5,
                    "source_page": 1,
                    "source_text": "bpm",
                    "char_start": None,
                    "char_end": None,
                },
                "date": _empty_field(),
            }
        )

    hb = re.search(
        r"(?:haemoglobin|hemoglobin)\s*[:#]?\s*([0-9.]+)\s*g/dL",
        document_text,
        re.I,
    )
    if hb:
        full["labs"].append(
            {
                "test_name": {
                    "value": "Haemoglobin",
                    "confidence": 0.65,
                    "source_page": 1,
                    "source_text": "Haemoglobin",
                    "char_start": None,
                    "char_end": None,
                },
                "value": _field_from_match(hb, 0.6),
                "unit": {
                    "value": "g/dL",
                    "confidence": 0.5,
                    "source_page": 1,
                    "source_text": "g/dL",
                    "char_start": None,
                    "char_end": None,
                },
                "reference_range": _empty_field(),
                "date": _empty_field(),
            }
        )

    if section == "demographics":
        return json.dumps({"demographics": full["demographics"]})
    if section == "vitals":
        return json.dumps({"vitals": full["vitals"]})
    if section == "labs":
        return json.dumps({"labs": full["labs"]})
    return json.dumps(full)
