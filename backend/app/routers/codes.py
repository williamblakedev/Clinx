"""Standard lab codes: search, approve or reject a result's code, and manage approved mappings."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..auth.deps import AuthContext, get_current_user, require_role
from ..coding import service
from ..coding.codeset import active_set, get_entry
from ..coding.search import candidates
from ..coding.specimen import from_words
from ..db import get_db
from ..models import CodeMapping, ExtractionField, ResultCode
from ..schemas import CodeCandidate, CodeDecision, CodeMappingOut, CodeSetOut, DocumentDetail
from .documents import (
    PROCESSING_STATUSES,
    SIGNED_OFF_STATUSES,
    _get_doc_scoped,
    _latest_extraction,
    _now,
    _reopen,
    get_document,
)

router = APIRouter(tags=["codes"])


@router.get("/codes/set", response_model=CodeSetOut | None)
def get_code_set(_: AuthContext = Depends(get_current_user), db: Session = Depends(get_db)) -> CodeSetOut | None:
    """The release in use, with the notice its licence requires. Null until one is imported."""
    s = active_set(db)
    return s and CodeSetOut(system=s.system, version=s.version, notice=s.notice, entry_count=s.entry_count)


@router.get("/codes/search", response_model=list[CodeCandidate])
def search_codes(
    q: str = Query(min_length=1, max_length=200),
    unit: str = Query(default="", max_length=100),
    _: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[CodeCandidate]:
    release = active_set(db)
    if release is None:
        return []
    exact = get_entry(db, release.id, q.strip())
    found = [exact] if exact else candidates(db, release.id, q, unit, from_words(q), 20)
    return [CodeCandidate(code=e.code, name=e.name, units=e.units, specimen=e.specimen) for e in found]


@router.put("/documents/{document_id}/codes", response_model=DocumentDetail)
def decide_code(
    document_id: str,
    body: CodeDecision,
    ctx: AuthContext = Depends(require_role("admin", "reviewer")),
    db: Session = Depends(get_db),
) -> DocumentDetail:
    """Approve a code for one result (the suggestion, or another one), or reject it."""
    audit.lock_chain(db)
    doc = _get_doc_scoped(db, document_id, ctx)
    if doc.status in PROCESSING_STATUSES:
        raise HTTPException(status_code=409, detail="Document is still processing")
    if doc.locked_by and doc.locked_by != ctx.user_id:
        raise HTTPException(status_code=409, detail="Document is locked by another user")
    extraction = _latest_extraction(db, document_id)
    target = extraction and db.scalar(select(ResultCode).where(
        ResultCode.extraction_id == extraction.id, ResultCode.row_path == body.row_path))
    if not target:
        raise HTTPException(status_code=404, detail="That result has no code to review")
    fields = db.scalars(select(ExtractionField).where(ExtractionField.extraction_id == extraction.id)).all()
    row = next((r for r in service.lab_rows(list(fields), extraction.raw_text) if r.path == body.row_path), None)
    if row is None:
        raise HTTPException(status_code=409, detail="That result no longer has a test name")

    # An assistant can change a suggestion at any time, so on its suggestions the reviewer must say which code they saw.
    told = "seen_code" in body.model_fields_set
    if body.code is None and (body.seen_code != target.code if told else target.source == "assistant"):
        raise HTTPException(status_code=409, detail="The suggested code has changed. Reload the document and check it again")

    mapping_revoked = remember = False
    before = {"status": target.status, "code": target.code}
    if body.action == "approve":
        release = active_set(db)
        entry = get_entry(db, release.id, body.code or target.code or "") if release else None
        if entry is None:
            raise HTTPException(status_code=422, detail="That code isn't in the active code set")
        problems = service.conflicts(row, entry)
        if problems and not body.override:
            raise HTTPException(status_code=422, detail={"message": "; ".join(problems), "conflicts": problems})
        # Never saved: an overridden conflict, or a result whose document has several kinds of specimen.
        remember = body.remember and not problems and not row.mixed
        mapping_revoked = service.approve(db, target, row, entry, release, ctx.user_id, remember=remember)
    else:
        mapping_revoked = service.reject(db, target, row, ctx.user_id, forget=body.remember)
    audit.record(
        db, event_type=f"code.{target.status}", action_type="code", organization_id=ctx.organization_id,
        document_id=doc.id, actor=ctx.email, user_id=ctx.user_id, session_id=ctx.session_id,
        before=before, after={"status": target.status, "code": target.code},
        payload={"row_path": target.row_path, "system": target.system, "version": target.version,
                 "remember": remember, "override": body.override, "mapping_revoked": mapping_revoked, "evidence": target.evidence},
    )
    if doc.status in SIGNED_OFF_STATUSES:
        _reopen(db, doc, ctx)
    db.commit()
    return get_document(document_id, ctx, db)


@router.get("/codes/mappings", response_model=list[CodeMappingOut])
def list_mappings(ctx: AuthContext = Depends(get_current_user), db: Session = Depends(get_db)) -> list[CodeMappingOut]:
    rows = db.scalars(select(CodeMapping).where(
        CodeMapping.organization_id == ctx.organization_id, CodeMapping.revoked_at.is_(None)
    ).order_by(CodeMapping.name_key)).all()
    return [CodeMappingOut(id=m.id, name=m.name_key, unit=m.unit_key, specimen=m.specimen, system=m.system,
                           version=m.version, code=m.code, display=m.display, approved_by=m.approved_by,
                           approved_at=m.approved_at) for m in rows]


@router.delete("/codes/mappings/{mapping_id}", status_code=204, response_model=None)
def revoke_mapping(mapping_id: str, ctx: AuthContext = Depends(require_role("admin")), db: Session = Depends(get_db)) -> None:
    """Stop reusing a mapping. The row stays, with who revoked it; results already coded keep their code."""
    audit.lock_chain(db)
    m = db.get(CodeMapping, mapping_id)
    if m is None or m.organization_id != ctx.organization_id or m.revoked_at is not None:
        raise HTTPException(status_code=404, detail="Mapping not found")
    m.revoked_by, m.revoked_at = ctx.user_id, _now()
    audit.record(db, event_type="mapping.revoked", action_type="code", organization_id=ctx.organization_id,
                 actor=ctx.email, user_id=ctx.user_id, session_id=ctx.session_id,
                 before={"name": m.name_key, "unit": m.unit_key, "specimen": m.specimen, "code": m.code})
    db.commit()
