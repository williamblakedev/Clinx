"""Give each lab row a standard code, and keep the codes a person has approved.

Nothing here is trusted on its own: a new code is only ever a suggestion until a reviewer approves it. The one
exception is a mapping that a person in the same organization already approved for the same name, unit and specimen.
It is used only when the specimen is certain and the checks still pass; otherwise it is a suggestion too.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CodeEntry, CodeMapping, CodeSet, Extraction, ExtractionField, ResultCode
from . import specimen as specimens
from . import units
from .choose import CODING_PROMPT_VERSION, Question, choose
from .codeset import active_set, get_entry
from .search import candidates
from .text import exact_key

logger = logging.getLogger("clinx.coding")

SUGGESTED, NOT_SURE, APPROVED, REJECTED = "suggested", "not_sure", "approved", "rejected"
OFFERED = 20  # candidates the model chooses from
KEPT = 8  # candidates stored for the reviewer
_ROW = re.compile(r"(labs\[\d+\])\.(\w+)$")


@dataclass
class Row:
    path: str
    name: str = ""
    value: str = ""
    unit: str = ""
    reference_range: str = ""
    specimen: str | None = None
    mixed: bool = False  # the document has other kinds of specimen, so this one may have been read wrongly

    @property
    def certain(self) -> bool:
        """Only then may an earlier approval be reused without asking: sodium in urine and in serum share a name and unit."""
        return self.specimen not in (None, "fluid") and not self.mixed


def lab_rows(fields: list[ExtractionField], raw_text: str = "") -> list[Row]:
    """Current values of each lab row that has a name, corrections included."""
    rows: dict[str, Row] = {}
    starts: dict[str, int | None] = {}
    for f in fields:
        m = _ROW.match(f.json_path)
        if not m:
            continue
        row = rows.setdefault(m.group(1), Row(m.group(1)))
        value = (f.corrected_value if f.is_corrected or f.corrected_value is not None else f.value) or ""
        if m.group(2) == "test_name":
            row.name, starts[row.path] = value.strip(), f.char_start
        elif m.group(2) in ("value", "unit", "reference_range"):
            setattr(row, m.group(2), value.strip())
    for row in rows.values():
        row.specimen = specimens.of_row(row.name, raw_text, starts.get(row.path))
        row.mixed = not specimens.is_certain(row.name, raw_text)
    return sorted((r for r in rows.values() if r.name), key=lambda r: int(re.sub(r"\D", "", r.path)))


def mapping_key(row: Row) -> tuple[str, str, str]:
    parsed = units.parse(row.unit)
    return exact_key(row.name)[:256], (parsed.ucum if parsed else re.sub(r"\s+", "", row.unit.lower()))[:64], row.specimen or ""


def _checks(row: Row, entry: CodeEntry) -> dict:
    return {"unit": units.fits(row.unit, entry.property, entry.units), "specimen": specimens.fits(row.specimen, entry.specimen)}


def conflicts(row: Row, entry: CodeEntry) -> list[str]:
    checks, out = _checks(row, entry), []
    if checks["unit"] is False:
        out.append(f"The unit {row.unit} doesn't fit {entry.name}")
    if checks["specimen"] is False:
        out.append(f"The report says {row.specimen}, but this code is for {entry.specimen}")
    return out


def _brief(entry: CodeEntry) -> dict:
    return {"code": entry.code, "name": entry.name, "units": entry.units, "specimen": entry.specimen}


def set_code(target: ResultCode, row: Row, release: CodeSet, entry: CodeEntry | None) -> None:
    """Point a result at a code (or none) and work out the converted value and evidence again."""
    # A new value keeps the same code, so whether search agreed with it still holds.
    known = {k: v for k, v in (target.evidence or {}).items() if k == "search_agrees" and entry and target.code == entry.code}
    target.system, target.version = release.system, release.version
    target.code, target.display = (entry.code, entry.name) if entry else (None, "")
    target.evidence = {
        "name": row.name, "unit": row.unit, "value": row.value, "specimen": row.specimen, "mixed": row.mixed,
        "checks": _checks(row, entry) if entry else {},
        "conflicts": conflicts(row, entry) if entry else [],
        "prompt_version": CODING_PROMPT_VERSION if target.source == "model" else None,
        **known,
    }
    wanted = entry.units.split(";")[0] if entry else None
    converted = units.convert(row.value, row.unit, wanted)
    same = converted and (parsed := units.parse(row.unit)) and parsed.ucum == converted[1]
    target.converted_value, target.converted_unit = (None, None) if converted is None or same else converted


def live_mapping(db: Session, organization_id: str, row: Row) -> CodeMapping | None:
    name, unit, specimen = mapping_key(row)
    return db.scalar(select(CodeMapping).where(
        CodeMapping.organization_id == organization_id, CodeMapping.name_key == name, CodeMapping.unit_key == unit,
        CodeMapping.specimen == specimen, CodeMapping.revoked_at.is_(None)))


def code_rows(db: Session, extraction: Extraction, rows: list[Row], ask: Callable[..., str] | None = None,
              model: Callable[[], str] = lambda: "") -> list[ResultCode]:
    """Code these rows, replacing what they had. Without `ask`, the top search result is only offered, never chosen."""
    release = active_set(db)
    if release is None or not rows:
        return []
    kept = {r.row_path: r for r in db.scalars(select(ResultCode).where(ResultCode.extraction_id == extraction.id))}
    results, open_rows = [], []
    for row in rows:
        target = kept.get(row.path) or ResultCode(
            organization_id=extraction.organization_id, document_id=extraction.document_id,
            extraction_id=extraction.id, row_path=row.path)
        target.status, target.source, target.reason, target.model = NOT_SURE, "search", "", ""
        target.reviewed_by = target.reviewed_at = None
        results.append(target)
        found = candidates(db, release.id, row.name, row.unit, row.specimen, OFFERED)
        target.candidates = [_brief(e) for e in found[:KEPT]]
        mapping = live_mapping(db, extraction.organization_id, row)
        entry = get_entry(db, release.id, mapping.code) if mapping else None
        if mapping and entry and not conflicts(row, entry):
            target.source = "memory"
            if row.certain:
                target.status, target.reason = APPROVED, "Approved before for this name, unit and specimen"
                target.reviewed_by, target.reviewed_at = mapping.approved_by, mapping.approved_at
            else:
                target.status = SUGGESTED
                target.reason = "Approved before for this name and unit, but the specimen isn't certain here, so check it"
            set_code(target, row, release, entry)
            continue
        set_code(target, row, release, None)
        target.reason = "Not coded yet: pick a code" if found else "No candidate codes were found"
        if found:
            open_rows.append((target, row, found))
    if ask and open_rows:
        answers = choose([Question(r.name, r.unit, r.specimen, r.reference_range, [_brief(e) for e in found])
                          for _, r, found in open_rows], ask)
        for (target, row, found), answer in zip(open_rows, answers, strict=True):
            target.source, target.reason, target.model = "model", answer.reason, model()[:128]
            entry = None if answer.index is None else found[answer.index]
            if entry and (problems := conflicts(row, entry)):
                target.reason, entry = f"The model chose {entry.code}, but: {'; '.join(problems)}", None
            target.status = SUGGESTED if entry else NOT_SURE
            set_code(target, row, release, entry)
            if entry:  # only decides which codes a reviewer sees first
                target.evidence = {**target.evidence, "search_agrees": entry.id == found[0].id}
            if entry and entry.code not in [c["code"] for c in target.candidates]:
                target.candidates = [_brief(entry), *target.candidates[:KEPT - 1]]
    db.add_all(results)
    db.flush()
    return results


def refresh(db: Session, extraction: Extraction, fields: list[ExtractionField], changed: set[str]) -> list[dict]:
    """After a reviewer changes rows: a new name or unit needs a new decision, a new value only needs converting again.

    Returns the approvals this undid, for the audit log.
    """
    release = active_set(db)
    if release is None:
        return []
    touched = {m.group(1): set() for p in changed if (m := _ROW.match(p))}
    for p in changed:
        if m := _ROW.match(p):
            touched[m.group(1)].add(m.group(2))
    rows = {r.path: r for r in lab_rows(fields, extraction.raw_text) if r.path in touched}
    kept = {r.row_path: r for r in db.scalars(select(ResultCode).where(
        ResultCode.extraction_id == extraction.id, ResultCode.row_path.in_(list(touched))))}
    approved = {p: t.code for p, t in kept.items() if t.status == APPROVED}
    again, undone = [], []
    for path, columns in touched.items():
        row, target = rows.get(path), kept.get(path)
        if path in approved and (row is None or columns & {"test_name", "unit"}):
            undone.append({"row_path": path, "code": approved[path]})
        if row is None:
            if target:
                db.delete(target)  # the test name was cleared, so there is nothing to code
        elif target is None or columns & {"test_name", "unit"}:
            again.append(row)
        elif "value" in columns:
            # From the release it was coded with, which may no longer be the active one.
            own = db.scalar(select(CodeSet).where(CodeSet.system == target.system, CodeSet.version == target.version))
            entry = get_entry(db, own.id, target.code) if own and target.code else None
            if target.status == REJECTED:
                target.evidence = {**target.evidence, "value": row.value}
            elif target.code and entry is None:
                again.append(row)
            else:
                set_code(target, row, own or release, entry)
    code_rows(db, extraction, again)
    return undone


def reject(db: Session, target: ResultCode, row: Row, user_id: str, forget: bool) -> bool:
    """Returns whether a saved mapping was revoked: otherwise the rejected code would come back on the next document."""
    now = datetime.now(timezone.utc)
    target.status, target.source, target.reason = REJECTED, "reviewer", ""
    target.reviewed_by, target.reviewed_at = user_id, now
    target.converted_value = target.converted_unit = None
    mapping = live_mapping(db, target.organization_id, row) if forget else None
    if mapping is None or mapping.code != target.code:
        return False
    mapping.revoked_by, mapping.revoked_at = user_id, now
    return True


def propose(target: ResultCode, row: Row, entry: CodeEntry, release: CodeSet, reason: str) -> None:
    """An AI assistant's idea. It replaces the suggestion a reviewer sees, and is never more than a suggestion."""
    # Its last idea makes way for this one. The candidates that search found always stay.
    earlier = (target.evidence or {}).get("proposed")
    found = [c for c in target.candidates if c["code"] != earlier]
    target.source, target.reason, target.model = "assistant", reason, ""
    set_code(target, row, release, entry)
    target.status, target.reviewed_by, target.reviewed_at = SUGGESTED, None, None
    if entry.code not in [c["code"] for c in found]:
        found.append(_brief(entry))
        target.evidence = {**target.evidence, "proposed": entry.code}
    target.candidates = found


def approve(db: Session, target: ResultCode, row: Row, entry: CodeEntry, release: CodeSet, user_id: str, remember: bool) -> bool:
    """Returns whether an older mapping for the same name, unit and specimen was replaced."""
    now = datetime.now(timezone.utc)
    if entry.code != target.code or target.source == "memory":
        target.source, target.reason = "reviewer", ""
    set_code(target, row, release, entry)
    target.status, target.reviewed_by, target.reviewed_at = APPROVED, user_id, now
    if not remember:
        return False
    old = live_mapping(db, target.organization_id, row)
    if old and (old.code, old.version) == (entry.code, release.version):
        return False
    if old:
        old.revoked_by, old.revoked_at = user_id, now
        db.flush()  # only one live mapping per key is allowed
    name, unit, specimen = mapping_key(row)
    db.add(CodeMapping(organization_id=target.organization_id, name_key=name, unit_key=unit, specimen=specimen,
                       system=release.system, version=release.version, code=entry.code, display=entry.name,
                       approved_by=user_id, approved_at=now))
    return old is not None
