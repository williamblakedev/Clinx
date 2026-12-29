"""What an AI assistant may do (mcp_server/ calls these): look up codes, see what is undecided, and suggest a code.

It can't approve, reject, correct or sign off anything, and it never sees a patient's details, a result's value or a
filename. The limits are here and in auth/deps.py, not in the MCP server, so they hold however the login is used.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..auth.deps import AuthContext, get_assistant
from ..coding import service
from ..coding.codeset import active_set, get_entry
from ..db import get_db
from ..models import Document, DocumentStatus, Extraction, ExtractionField, ResultCode
from ..schemas import AssistantCode, AssistantQueueItem, CodeCandidate, CodeProposal, CodeSetOut
from . import codes
from .documents import _get_doc_scoped, _latest_extraction

router = APIRouter(prefix="/assistant", tags=["assistant"])

OPEN = (DocumentStatus.READY_FOR_REVIEW, DocumentStatus.IN_REVIEW)
UNDECIDED = (service.SUGGESTED, service.NOT_SURE)


def _brief(target: ResultCode) -> AssistantCode:
    evidence = target.evidence or {}
    checks = evidence.get("checks") or {}
    return AssistantCode(
        row_path=target.row_path, test_name=evidence.get("name") or "", unit=evidence.get("unit") or "",
        specimen=evidence.get("specimen"), status=target.status, source=target.source, code=target.code,
        display=target.display, reason=target.reason, unit_fits=checks.get("unit"), specimen_fits=checks.get("specimen"),
        candidates=[CodeCandidate(**c) for c in target.candidates or []])


@router.get("/codes/set", response_model=CodeSetOut | None)
def code_set(ctx: AuthContext = Depends(get_assistant), db: Session = Depends(get_db)) -> CodeSetOut | None:
    return codes.get_code_set(ctx, db)


@router.get("/codes/search", response_model=list[CodeCandidate])
def search(
    q: str = Query(min_length=1, max_length=200),
    unit: str = Query(default="", max_length=100),
    ctx: AuthContext = Depends(get_assistant),
    db: Session = Depends(get_db),
) -> list[CodeCandidate]:
    return codes.search_codes(q, unit, ctx, db)


@router.get("/queue", response_model=list[AssistantQueueItem])
def queue(ctx: AuthContext = Depends(get_assistant), db: Session = Depends(get_db)) -> list[AssistantQueueItem]:
    """Documents under review that still have a code to decide, oldest first."""
    latest = (select(Extraction.id).where(Extraction.document_id == Document.id)
              .order_by(Extraction.created_at.desc()).limit(1).correlate(Document).scalar_subquery())
    undecided = func.count().filter(ResultCode.status.in_(UNDECIDED))
    found = db.execute(
        select(Document.id, Document.status, func.count(), undecided)
        .join(ResultCode, ResultCode.extraction_id == latest)
        .where(Document.organization_id == ctx.organization_id, Document.deleted_at.is_(None), Document.status.in_(OPEN))
        .group_by(Document.id).having(undecided > 0).order_by(Document.created_at)).all()
    return [AssistantQueueItem(document_id=d, status=s, results=n, undecided=u) for d, s, n, u in found]


@router.get("/documents/{document_id}/codes", response_model=list[AssistantCode])
def explain(document_id: str, ctx: AuthContext = Depends(get_assistant), db: Session = Depends(get_db)) -> list[AssistantCode]:
    doc = _get_doc_scoped(db, document_id, ctx)
    extraction = _latest_extraction(db, doc.id)
    if extraction is None:
        return []
    rows = db.scalars(select(ResultCode).where(ResultCode.extraction_id == extraction.id)).all()
    return sorted(map(_brief, rows), key=lambda c: int("".join(filter(str.isdigit, c.row_path))))


@router.post("/documents/{document_id}/proposals", response_model=AssistantCode)
def propose(
    document_id: str,
    body: CodeProposal,
    ctx: AuthContext = Depends(get_assistant),
    db: Session = Depends(get_db),
) -> AssistantCode:
    """Suggest a code for a result nobody has decided yet. A reviewer still has to approve it."""
    audit.lock_chain(db)
    doc = _get_doc_scoped(db, document_id, ctx)
    if doc.status not in OPEN:
        raise HTTPException(status_code=409, detail="This document isn't under review")
    if doc.locked_by:
        raise HTTPException(status_code=409, detail="A reviewer has locked this document")
    extraction = _latest_extraction(db, doc.id)
    target = extraction and db.scalar(select(ResultCode).where(
        ResultCode.extraction_id == extraction.id, ResultCode.row_path == body.row_path))
    if not target:
        raise HTTPException(status_code=404, detail="That result has no code to review")
    if target.status not in UNDECIDED:
        raise HTTPException(status_code=409, detail="A person has already decided this code")
    if target.source == "memory":  # its reason says a colleague approved this code before, which must not be hidden
        raise HTTPException(status_code=409, detail="A person approved this code on an earlier document, so a person decides here")
    fields = db.scalars(select(ExtractionField).where(ExtractionField.extraction_id == extraction.id)).all()
    row = next((r for r in service.lab_rows(list(fields), extraction.raw_text) if r.path == body.row_path), None)
    if row is None:
        raise HTTPException(status_code=409, detail="That result no longer has a test name")
    release = active_set(db)
    entry = get_entry(db, release.id, body.code) if release else None
    if entry is None:
        raise HTTPException(status_code=422, detail="That code isn't in the active code set")
    if problems := service.conflicts(row, entry):  # only a person may override these
        raise HTTPException(status_code=422, detail="; ".join(problems))
    before = {"status": target.status, "code": target.code, "source": target.source, "reason": target.reason}
    service.propose(target, row, entry, release, body.reason)
    audit.record(
        db, event_type="code.proposed", action_type="code", organization_id=ctx.organization_id, document_id=doc.id,
        actor=ctx.email, user_id=ctx.user_id, session_id=ctx.session_id, before=before,
        after={"status": target.status, "code": target.code, "source": target.source},
        payload={"row_path": target.row_path, "system": target.system, "version": target.version, "reason": body.reason},
    )
    db.commit()
    return _brief(target)
