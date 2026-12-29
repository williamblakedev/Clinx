"""Export builders: JSON, flat CSV, and a minimal FHIR (R4) subset.

Every export embeds both the extraction schema version (the internal
ClinicalRecord shape) and the export schema version (the per-format contract).
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime

from ..constants import EXPORT_SCHEMA_VERSION
from ..coding.codeset import SYSTEM_URIS
from ..models import Document, Extraction, ExtractionField, ResultCode
from ..pipeline.unflatten import fields_to_clinical_record, lab_row_paths

# Row path (labs[3]) to its approved code. Suggestions are never exported.
Codes = dict[str, ResultCode]
CONVERTED_URL = "https://github.com/williamblakedev/Clinx/fhir/converted-value"


def _meta(doc: Document, ext: Extraction, export_format: str) -> dict:
    return {
        "export_schema_version": EXPORT_SCHEMA_VERSION,
        "extraction_schema_version": ext.extraction_schema_version or "",
        "format": export_format,
        "document_id": doc.id,
        "organization_id": doc.organization_id,
        "filename": doc.filename,
        "status": doc.status,
        "document_type": ext.document_type,
        "model_version": ext.model_version,
        "prompt_version": ext.prompt_version,
    }


def _coding(c: ResultCode) -> dict:
    return {"system": SYSTEM_URIS.get(c.system, c.system), "version": c.version, "code": c.code, "display": c.display}


def build_json(doc: Document, ext: Extraction, fields: list[ExtractionField], codes: Codes) -> dict:
    record = fields_to_clinical_record(fields, use_corrected=True)
    return {
        "meta": _meta(doc, ext, "json"),
        "record": record.model_dump(),
        # Position in record.labs, so a code can be matched to its result.
        "lab_codes": [
            {"lab": i, **_coding(c), "converted_value": c.converted_value, "converted_unit": c.converted_unit,
             "evidence": c.evidence, "source": c.source, "approved_by": c.reviewed_by}
            for i, path in enumerate(lab_row_paths(fields)) if (c := codes.get(path))
        ],
    }


def build_csv(doc: Document, ext: Extraction, fields: list[ExtractionField], codes: Codes) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["json_path", "label", "value", "confidence", "source_page", "is_corrected",
         "code_system", "code_version", "code", "converted_value", "converted_unit"]
    )
    for f in sorted(fields, key=lambda r: r.json_path):
        # A corrected field with no value was cleared on purpose: don't export the machine value.
        value = f.corrected_value if f.is_corrected or f.corrected_value is not None else f.value
        row, _, column = f.json_path.partition(".")
        c = codes.get(row)
        code = [c.system, c.version, c.code] if c and column == "test_name" else [""] * 3
        converted = [c.converted_value or "", c.converted_unit or ""] if c and column == "value" else [""] * 2
        writer.writerow(
            [f.json_path, f.label, value or "", f"{f.confidence:.3f}", f.source_page or "", f.is_corrected, *code, *converted]
        )
    return buf.getvalue()


def _parse(value: str, fmt: str) -> date | None:
    try:
        return datetime.strptime(value, fmt).date()
    except ValueError:
        return None


def _iso_date(value: str) -> str | None:
    """ISO date, or None when unparseable or day/month order is ambiguous (FHIR needs ISO)."""
    text = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", value.strip(), flags=re.I)
    text = " ".join(re.split(r"[\s,./-]+", text)).strip()
    for fmt in ("%Y %m %d", "%Y%m%d", "%d %b %Y", "%d %B %Y", "%d%b%Y", "%b %d %Y", "%B %d %Y"):
        if parsed := _parse(text, fmt):
            return parsed.isoformat()
    candidates = {d for fmt in ("%d %m %Y", "%m %d %Y") if (d := _parse(text, fmt))}
    return candidates.pop().isoformat() if len(candidates) == 1 else None


def _quantity(value: str, ucum: str | None) -> dict:
    """A FHIR Quantity. "<5" becomes a value of 5 with the comparator "<"."""
    m = re.fullmatch(r"([<>]=?)?(.+)", value.replace("≤", "<=").replace("≥", ">="))
    out: dict = {"value": float(m.group(2)), "unit": ucum or ""}
    if m.group(1):
        out["comparator"] = m.group(1)
    if ucum:
        out |= {"system": "http://unitsofmeasure.org", "code": ucum}
    return out


def _observation(code_text: str, value: str | None, unit: str | None, subject_ref: str) -> dict:
    obs: dict = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"text": code_text},
        "subject": {"reference": subject_ref},
    }
    if value is not None and value != "":
        try:
            obs["valueQuantity"] = {"value": float(value), "unit": unit or ""}
        except ValueError:
            obs["valueString"] = value
    return obs


def build_fhir_bundle(doc: Document, ext: Extraction, fields: list[ExtractionField], codes: Codes) -> dict:
    """Minimal FHIR R4 collection bundle: one Patient + Observations."""
    record = fields_to_clinical_record(fields, use_corrected=True)
    demo = record.demographics

    patient_id = f"patient-{doc.id}"
    subject_ref = f"Patient/{patient_id}"

    patient: dict = {
        "resourceType": "Patient",
        "id": patient_id,
    }
    if demo.subject_id.value:
        patient["identifier"] = [{"value": demo.subject_id.value}]
    if demo.sex.value:
        patient["gender"] = demo.sex.value.lower()
    if demo.date_of_birth.value and (birth_date := _iso_date(demo.date_of_birth.value)):
        patient["birthDate"] = birth_date

    entries: list[dict] = [{"resource": patient}]

    for v in record.vitals:
        name = v.type.value or "Vital"
        entries.append({"resource": _observation(name, v.value.value, v.unit.value, subject_ref)})

    for path, lab in zip(lab_row_paths(fields), record.labs, strict=True):
        name = lab.test_name.value or "Lab"
        obs = _observation(name, lab.value.value, lab.unit.value, subject_ref)
        if c := codes.get(path):
            obs["code"]["coding"] = [_coding(c)]
            if c.converted_value:
                # The reported value stays the Observation's value. The converted one sits beside it.
                obs["extension"] = [{"url": CONVERTED_URL, "valueQuantity": _quantity(c.converted_value, c.converted_unit)}]
        entries.append({"resource": obs})

    return {
        "resourceType": "Bundle",
        "type": "collection",
        "meta": {
            "tag": [
                {"system": "clinx/export-schema-version", "code": EXPORT_SCHEMA_VERSION},
                {
                    "system": "clinx/extraction-schema-version",
                    "code": ext.extraction_schema_version or "",
                },
            ]
        },
        "entry": entries,
    }
