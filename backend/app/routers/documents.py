from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

import fitz  # PyMuPDF
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..auth.deps import AuthContext, get_current_user, require_role
from ..coding import service as coding
from ..constants import CORRECTION_REQUIRED_THRESHOLD
from ..db import get_db
from ..metrics_events import record_metric
from ..models import (
    AuditLog,
    Correction,
    Document,
    DocumentAssignment,
    DocumentStatus,
    Extraction,
    ExtractionField,
    Organization,
    ResultCode,
)
from ..schemas import (
    AssignRequest,
    CorrectionRequest,
    DocumentDetail,
    DocumentSummary,
    ExtractionRun,
    FieldOut,
    NewRow,
    ResultCodeOut,
    ValidationBlocker,
)
from ..pipeline.evidence import ISSUE_TEXT
from ..storage import get_object_bytes, put_object
from ..tasks import process_document, reprocess_document

router = APIRouter(prefix="/documents", tags=["documents"])

PROCESSING_STATUSES = {
    DocumentStatus.UPLOADED,
    DocumentStatus.PROCESSING,
    DocumentStatus.EXTRACTING_TEXT,
    DocumentStatus.EXTRACTING_STRUCTURED,
}


# Signed-off states: changing the data afterwards needs a fresh sign-off.
SIGNED_OFF_STATUSES = {
    DocumentStatus.VALIDATED,
    DocumentStatus.APPROVED,
    DocumentStatus.EXPORTED,
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _summary(doc: Document) -> DocumentSummary:
    return DocumentSummary(
        id=doc.id,
        organization_id=doc.organization_id,
        filename=doc.filename,
        status=doc.status,
        page_count=doc.page_count,
        error=doc.error,
        assigned_to=doc.assigned_to,
        locked_by=doc.locked_by,
        approved_by=doc.approved_by,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _get_doc_scoped(db: Session, document_id: str, ctx: AuthContext) -> Document:
    doc = db.get(Document, document_id)
    if doc is None or doc.organization_id != ctx.organization_id or doc.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


def _latest_extraction(db: Session, document_id: str) -> Extraction | None:
    return db.scalars(
        select(Extraction)
        .where(Extraction.document_id == document_id)
        .order_by(Extraction.created_at.desc())
        .limit(1)
    ).first()


def _field_out(r: ExtractionField) -> FieldOut:
    return FieldOut(
        id=r.id,
        json_path=r.json_path,
        label=r.label,
        value=r.value,
        corrected_value=r.corrected_value,
        is_corrected=r.is_corrected,
        confidence=r.confidence,
        source_page=r.source_page,
        source_text=r.source_text,
        char_start=r.char_start,
        char_end=r.char_end,
        review_required=r.review_required,
        correction_required=r.correction_required,
        issues=[ISSUE_TEXT.get(code, code) for code in r.issues or []],
        is_manual=r.is_manual,
        boxes=r.boxes or [],
        decision=r.decision or {},
    )


def _run_out(e: Extraction) -> ExtractionRun:
    answered = [c["answered_model"] for c in e.llm_calls or [] if c.get("answered_model")]
    return ExtractionRun(
        answered_by=list(dict.fromkeys(answered)),
        llm_calls=len(e.llm_calls or []),
        input_tokens=e.input_tokens,
        output_tokens=e.output_tokens,
        cost_usd=e.cost_usd,
        llm_latency_ms=e.llm_latency_ms,
    )


def _codes_out(db: Session, extraction: Extraction) -> list[ResultCodeOut]:
    rows = db.scalars(select(ResultCode).where(ResultCode.extraction_id == extraction.id)).all()
    names = [n for n in ResultCodeOut.model_fields]
    return sorted((ResultCodeOut(**{n: getattr(r, n) for n in names}) for r in rows),
                  key=lambda c: int(re.sub(r"\D", "", c.row_path)))


def _reopen(db: Session, doc: Document, ctx: AuthContext) -> None:
    """A signed-off document whose data changed needs a fresh sign-off."""
    audit.record(
        db,
        event_type="document.reopened",
        action_type="reopen",
        organization_id=ctx.organization_id,
        document_id=doc.id,
        actor=ctx.email,
        user_id=ctx.user_id,
        session_id=ctx.session_id,
        before={"status": doc.status, "approved_by": doc.approved_by},
        after={"status": DocumentStatus.IN_REVIEW},
    )
    doc.status = DocumentStatus.IN_REVIEW
    doc.approved_by = None
    doc.approved_at = None


def _validation_blockers(fields: list[ExtractionField]) -> list[ValidationBlocker]:
    """Fields with confidence < 0.4 must be corrected or confirmed before validation."""
    blockers: list[ValidationBlocker] = []
    for f in fields:
        if f.correction_required and not f.is_corrected:
            blockers.append(
                ValidationBlocker(
                    field_id=f.id,
                    json_path=f.json_path,
                    label=f.label,
                    reason="; ".join(ISSUE_TEXT.get(code, code) for code in f.issues or []) or (
                        f"Confidence {f.confidence:.0%} is below "
                        f"{CORRECTION_REQUIRED_THRESHOLD:.0%}; correct or confirm it before validation"
                    ),
                )
            )
    return blockers


@router.post("", response_model=DocumentSummary, status_code=201)
def upload_document(
    file: UploadFile = File(...),
    ctx: AuthContext = Depends(require_role("admin", "reviewer")),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    # Not async: waiting for the audit chain lock would block the event loop.
    data = file.file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    doc_id = str(uuid.uuid4())
    object_key = f"{doc_id}/{file.filename or 'document.pdf'}"
    put_object(object_key, data, content_type=file.content_type or "application/pdf")

    doc = Document(
        id=doc_id,
        organization_id=ctx.organization_id,
        filename=file.filename or "document.pdf",
        content_type=file.content_type or "application/pdf",
        object_key=object_key,
        status=DocumentStatus.UPLOADED,
    )
    db.add(doc)
    audit.record(
        db,
        event_type="document.uploaded",
        action_type="create",
        organization_id=ctx.organization_id,
        document_id=doc.id,
        actor=ctx.email,
        user_id=ctx.user_id,
        session_id=ctx.session_id,
        payload={"filename": doc.filename, "bytes": len(data)},
    )
    db.commit()
    db.refresh(doc)

    process_document.delay(doc.id)
    return _summary(doc)


@router.get("", response_model=list[DocumentSummary])
def list_documents(
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DocumentSummary]:
    docs = db.scalars(
        select(Document)
        .where(
            Document.organization_id == ctx.organization_id,
            Document.deleted_at.is_(None),
        )
        .order_by(Document.created_at.desc())
    ).all()
    return [_summary(d) for d in docs]


@router.get("/queue", response_model=list[DocumentSummary])
def review_queue(
    status: str | None = Query(default=None),
    assignee: str | None = Query(default=None, description="user id or 'me'"),
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DocumentSummary]:
    stmt = select(Document).where(
        Document.organization_id == ctx.organization_id,
        Document.deleted_at.is_(None),
    )
    if status:
        stmt = stmt.where(Document.status == status)
    else:
        stmt = stmt.where(
            Document.status.in_(
                [DocumentStatus.READY_FOR_REVIEW, DocumentStatus.IN_REVIEW]
            )
        )
    if assignee:
        target = ctx.user_id if assignee == "me" else assignee
        stmt = stmt.where(Document.assigned_to == target)
    docs = db.scalars(stmt.order_by(Document.created_at.asc())).all()
    return [_summary(d) for d in docs]


@router.get("/{document_id}", response_model=DocumentDetail)
def get_document(
    document_id: str,
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentDetail:
    doc = _get_doc_scoped(db, document_id, ctx)

    extraction = _latest_extraction(db, document_id)
    fields: list[FieldOut] = []
    structured: dict = {}
    warnings: list[str] = []
    run: ExtractionRun | None = None
    codes: list[ResultCodeOut] = []
    model = model_version = prompt_version = document_type = method = None

    if extraction is not None:
        model = extraction.model
        model_version = extraction.model_version
        prompt_version = extraction.prompt_version
        document_type = extraction.document_type
        method = extraction.extraction_method
        structured = extraction.structured_json or {}
        warnings = extraction.warnings or []
        run = _run_out(extraction)
        rows = db.scalars(
            select(ExtractionField)
            .where(ExtractionField.extraction_id == extraction.id)
            .order_by(ExtractionField.confidence.asc())
        ).all()
        fields = [_field_out(r) for r in rows]
        codes = _codes_out(db, extraction)

    base = _summary(doc)
    return DocumentDetail(
        **base.model_dump(),
        model=model,
        model_version=model_version,
        prompt_version=prompt_version,
        document_type=document_type,
        extraction_method=method,
        structured_json=structured,
        warnings=warnings,
        run=run,
        fields=fields,
        codes=codes,
    )


@router.get("/{document_id}/file")
def get_document_file(
    document_id: str,
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    doc = _get_doc_scoped(db, document_id, ctx)
    data = get_object_bytes(doc.object_key)
    return Response(
        content=data,
        media_type=doc.content_type or "application/pdf",
        headers={"Content-Disposition": f'inline; filename="{doc.filename}"'},
    )


@router.get("/{document_id}/pages/{page}")
def get_page_image(
    document_id: str,
    page: int,
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """One page as a picture, so the review screen can mark where a value came from."""
    doc = _get_doc_scoped(db, document_id, ctx)
    try:
        pdf = fitz.open(stream=get_object_bytes(doc.object_key), filetype="pdf")
    except fitz.FileDataError as exc:
        raise HTTPException(status_code=422, detail="This file can't be shown as pages") from exc
    with pdf:
        if not 1 <= page <= pdf.page_count:
            raise HTTPException(status_code=404, detail="Page not found")
        shown = pdf[page - 1]
        # A fixed width, so an unusually large page can't use up the server's memory.
        scale = min(1600 / max(shown.rect.width, 1), 4000 / max(shown.rect.height, 1))
        image = shown.get_pixmap(matrix=fitz.Matrix(scale, scale)).tobytes("png")
    return Response(content=image, media_type="image/png", headers={"Cache-Control": "private, no-store"})


@router.post("/{document_id}/reprocess", response_model=DocumentSummary)
def reprocess_document_endpoint(
    document_id: str,
    ctx: AuthContext = Depends(require_role("admin", "reviewer")),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    audit.lock_chain(db)
    doc = _get_doc_scoped(db, document_id, ctx)
    if doc.status in PROCESSING_STATUSES:
        raise HTTPException(status_code=409, detail="Document is already processing")

    doc.status = DocumentStatus.PROCESSING
    doc.error = None
    doc.approved_by = None
    doc.approved_at = None
    audit.record(
        db,
        event_type="reprocess.requested",
        action_type="process",
        organization_id=ctx.organization_id,
        document_id=doc.id,
        actor=ctx.email,
        user_id=ctx.user_id,
        session_id=ctx.session_id,
        payload={},
    )
    db.commit()

    reprocess_document.delay(doc.id)
    return _summary(doc)


# ---------------------------------------------------------------------------
# Workflow: assignment, locking, approval
# ---------------------------------------------------------------------------


@router.post("/{document_id}/assign", response_model=DocumentSummary)
def assign_document(
    document_id: str,
    body: AssignRequest,
    ctx: AuthContext = Depends(require_role("admin", "reviewer")),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    doc = _get_doc_scoped(db, document_id, ctx)
    doc.assigned_to = body.assigned_to
    db.add(
        DocumentAssignment(
            document_id=doc.id,
            organization_id=ctx.organization_id,
            assigned_to=body.assigned_to,
            assigned_by=ctx.user_id,
        )
    )
    audit.record(
        db,
        event_type="document.assigned",
        action_type="assign",
        organization_id=ctx.organization_id,
        document_id=doc.id,
        actor=ctx.email,
        user_id=ctx.user_id,
        session_id=ctx.session_id,
        after={"assigned_to": body.assigned_to},
    )
    record_metric(
        db,
        organization_id=ctx.organization_id,
        event_type="document.assigned",
        document_id=doc.id,
        actor=ctx.email,
        payload={"assigned_to": body.assigned_to},
    )
    db.commit()
    db.refresh(doc)
    return _summary(doc)


@router.post("/{document_id}/lock", response_model=DocumentSummary)
def lock_document(
    document_id: str,
    ctx: AuthContext = Depends(require_role("admin", "reviewer")),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    audit.lock_chain(db)
    doc = _get_doc_scoped(db, document_id, ctx)
    if doc.locked_by and doc.locked_by != ctx.user_id:
        raise HTTPException(status_code=409, detail="Document is locked by another user")

    doc.locked_by = ctx.user_id
    doc.locked_at = _now()
    if doc.status == DocumentStatus.READY_FOR_REVIEW:
        doc.status = DocumentStatus.IN_REVIEW
    audit.record(
        db,
        event_type="document.locked",
        action_type="lock",
        organization_id=ctx.organization_id,
        document_id=doc.id,
        actor=ctx.email,
        user_id=ctx.user_id,
        session_id=ctx.session_id,
    )
    db.commit()
    db.refresh(doc)
    return _summary(doc)


@router.post("/{document_id}/unlock", response_model=DocumentSummary)
def unlock_document(
    document_id: str,
    ctx: AuthContext = Depends(require_role("admin", "reviewer")),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    audit.lock_chain(db)
    doc = _get_doc_scoped(db, document_id, ctx)
    if doc.locked_by and doc.locked_by != ctx.user_id and not ctx.is_admin:
        raise HTTPException(status_code=409, detail="Document is locked by another user")

    doc.locked_by = None
    doc.locked_at = None
    if doc.status == DocumentStatus.IN_REVIEW:
        doc.status = DocumentStatus.READY_FOR_REVIEW
    audit.record(
        db,
        event_type="document.unlocked",
        action_type="unlock",
        organization_id=ctx.organization_id,
        document_id=doc.id,
        actor=ctx.email,
        user_id=ctx.user_id,
        session_id=ctx.session_id,
    )
    db.commit()
    db.refresh(doc)
    return _summary(doc)


@router.post("/{document_id}/approve", response_model=DocumentSummary)
def approve_document(
    document_id: str,
    ctx: AuthContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> DocumentSummary:
    audit.lock_chain(db)
    doc = _get_doc_scoped(db, document_id, ctx)
    if doc.status != DocumentStatus.VALIDATED:
        raise HTTPException(status_code=409, detail="Only validated documents can be approved")

    # Four-eyes: the approver must differ from the validator and the last corrector.
    # The audit log is the only record of who validated (corrections may be empty).
    validation = db.scalars(
        select(AuditLog)
        .where(AuditLog.document_id == doc.id, AuditLog.event_type == "document.validated")
        .order_by(AuditLog.created_at.desc())
        .limit(1)
    ).first()
    if validation is None:
        raise HTTPException(
            status_code=409, detail="No validation on record; validate the document again"
        )
    # Corrections to an extraction that was since reprocessed no longer count.
    extraction = _latest_extraction(db, doc.id)
    last_correction = db.scalars(
        select(Correction)
        .join(ExtractionField, ExtractionField.id == Correction.field_id)
        .where(
            Correction.document_id == doc.id,
            ExtractionField.extraction_id == (extraction.id if extraction else None),
        )
        .order_by(Correction.created_at.desc())
        .limit(1)
    ).first()
    # Choosing a code is a decision about the data too. Reused mappings were not decided on this document.
    coded_here = extraction is not None and db.scalar(
        select(ResultCode.id).where(ResultCode.extraction_id == extraction.id, ResultCode.reviewed_by == ctx.user_id,
                                    ResultCode.source != "memory").limit(1))
    if (
        coded_here
        or validation.user_id == ctx.user_id
        or validation.actor == ctx.email
        or (last_correction is not None and last_correction.corrected_by == ctx.email)
    ):
        raise HTTPException(
            status_code=409,
            detail="Four-eyes principle: approver must differ from the validating, correcting or coding reviewer",
        )

    doc.approved_by = ctx.user_id
    doc.approved_at = _now()
    doc.status = DocumentStatus.APPROVED
    audit.record(
        db,
        event_type="document.approved",
        action_type="approve",
        organization_id=ctx.organization_id,
        document_id=doc.id,
        actor=ctx.email,
        user_id=ctx.user_id,
        session_id=ctx.session_id,
    )
    db.commit()
    db.refresh(doc)
    return _summary(doc)


@router.delete("/{document_id}", status_code=204)
def delete_document(
    document_id: str,
    ctx: AuthContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> Response:
    """Soft delete: hide the document; a retention job hard-purges later."""
    doc = _get_doc_scoped(db, document_id, ctx)
    doc.deleted_at = _now()
    audit.record(
        db,
        event_type="document.soft_deleted",
        action_type="delete",
        organization_id=ctx.organization_id,
        document_id=doc.id,
        actor=ctx.email,
        user_id=ctx.user_id,
        session_id=ctx.session_id,
    )
    db.commit()
    return Response(status_code=204)


@router.put("/{document_id}/fields", response_model=DocumentDetail)
def submit_corrections(
    document_id: str,
    body: CorrectionRequest,
    ctx: AuthContext = Depends(require_role("admin", "reviewer")),
    db: Session = Depends(get_db),
) -> DocumentDetail:
    audit.lock_chain(db)
    doc = _get_doc_scoped(db, document_id, ctx)
    if doc.status in PROCESSING_STATUSES:
        raise HTTPException(status_code=409, detail="Document is still processing")

    # Lock-ownership: if someone else holds the lock, block edits.
    if doc.locked_by and doc.locked_by != ctx.user_id:
        raise HTTPException(status_code=409, detail="Document is locked by another user")

    extraction = _latest_extraction(db, document_id)
    if extraction is None:
        raise HTTPException(status_code=409, detail="Document has no extraction yet")

    field_rows = db.scalars(
        select(ExtractionField).where(ExtractionField.extraction_id == extraction.id)
    ).all()
    field_map = {f.id: f for f in field_rows}

    actor_name = ctx.email
    applied = 0
    confirmed = 0
    changed: set[str] = set()
    for corr in body.corrections:
        field = field_map.get(corr.field_id)
        if field is None:
            continue

        current = field.corrected_value
        new_value = corr.new_value if (corr.new_value or "").strip() else None  # spaces alone are not a value
        same = new_value == (current or None)
        # Emptying a value the machine never read, and confirming there is none, can come in one request.
        if corr.confirmed and (same or not (new_value or field.value)):
            if field.review_required or field.correction_required:
                field.review_required = False
                field.correction_required = False
                audit.record(
                    db,
                    event_type="field.confirmed",
                    action_type="confirm",
                    organization_id=ctx.organization_id,
                    document_id=doc.id,
                    actor=actor_name,
                    user_id=ctx.user_id,
                    session_id=ctx.session_id,
                    after={"value": new_value},
                    payload={
                        "json_path": field.json_path,
                        "confidence": field.confidence,
                        "source_text": field.source_text,
                    },
                )
                confirmed += 1
        if same:
            continue

        old_value = current
        field.corrected_value = new_value
        field.is_corrected = new_value != field.value

        db.add(
            Correction(
                organization_id=ctx.organization_id,
                document_id=doc.id,
                field_id=field.id,
                json_path=field.json_path,
                old_value=old_value,
                new_value=new_value,
                corrected_by=actor_name,
            )
        )
        audit.record(
            db,
            event_type="field.corrected",
            action_type="correct",
            organization_id=ctx.organization_id,
            document_id=doc.id,
            actor=actor_name,
            user_id=ctx.user_id,
            session_id=ctx.session_id,
            before={"value": old_value, "machine_value": field.value},
            after={"value": new_value},
            payload={
                "json_path": field.json_path,
                "source_text": field.source_text,
            },
        )
        applied += 1
        changed.add(field.json_path)

    if changed:
        if undone := coding.refresh(db, extraction, list(field_rows), changed):
            audit.record(
                db,
                event_type="code.reset",
                action_type="code",
                organization_id=ctx.organization_id,
                document_id=doc.id,
                actor=actor_name,
                user_id=ctx.user_id,
                session_id=ctx.session_id,
                before={"approved": undone},
                payload={"reason": "the test name or unit was corrected"},
            )
    if applied and doc.status in SIGNED_OFF_STATUSES:
        _reopen(db, doc, ctx)

    # Still approved here means nothing changed (a change reopens it above): keep the approval.
    if body.validate and doc.status not in (DocumentStatus.APPROVED, DocumentStatus.EXPORTED):
        blockers = _validation_blockers(list(field_map.values()))
        if blockers:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "Validation blocked: low-confidence fields must be corrected or confirmed",
                    "blockers": [b.model_dump() for b in blockers],
                },
            )
        doc.status = DocumentStatus.VALIDATED
        doc.approved_by = None
        doc.approved_at = None
        # Release the lock on validation.
        doc.locked_by = None
        doc.locked_at = None
        audit.record(
            db,
            event_type="document.validated",
            action_type="validate",
            organization_id=ctx.organization_id,
            document_id=doc.id,
            actor=actor_name,
            user_id=ctx.user_id,
            session_id=ctx.session_id,
            payload={"corrections_applied": applied, "fields_confirmed": confirmed},
        )
        _record_reviewer_efficiency(db, doc, ctx)
    elif applied or confirmed:
        audit.record(
            db,
            event_type="fields.saved",
            action_type="correct",
            organization_id=ctx.organization_id,
            document_id=doc.id,
            actor=actor_name,
            user_id=ctx.user_id,
            session_id=ctx.session_id,
            payload={"corrections_applied": applied, "fields_confirmed": confirmed},
        )

    db.commit()
    return get_document(document_id, ctx, db)


_ROW_KINDS = {
    "vital": ("vitals", "type", "Vital", ("value", "unit", "date")),
    "lab": ("labs", "test_name", "Lab", ("value", "unit", "reference_range", "date")),
}
_DEMOGRAPHIC_LABELS = {"subject_id": "Subject ID", "age": "Age", "sex": "Sex", "date_of_birth": "Date of Birth"}
_COLUMN_LABELS = {"type": "Type", "test_name": "Test", "value": "Value", "unit": "Unit",
                  "reference_range": "Reference Range", "date": "Date"}


def _new_row_fields(body: NewRow, existing: list[ExtractionField]) -> list[tuple[str, str, str]]:
    """(json_path, label, value) for each field of a reviewer's row, after the rows already there."""
    if body.kind == "demographic":
        if body.name not in _DEMOGRAPHIC_LABELS:
            raise HTTPException(status_code=422, detail=f"Demographic must be one of {sorted(_DEMOGRAPHIC_LABELS)}")
        if body.unit or body.reference_range or body.date:
            raise HTTPException(status_code=422, detail="A demographic has only a value")
        path = f"demographics.{body.name}"
        if any(f.json_path == path for f in existing):
            raise HTTPException(status_code=409, detail="That field is already listed; correct it instead")
        return [(path, _DEMOGRAPHIC_LABELS[body.name], body.value)]
    if body.kind == "vital" and body.reference_range:
        raise HTTPException(status_code=422, detail="A vital has no reference range")

    section, name_column, title, columns = _ROW_KINDS[body.kind]
    used = [int(m.group(1)) for f in existing if (m := re.match(rf"{section}\[(\d+)\]", f.json_path))]
    index = max(used, default=-1) + 1
    values = [(name_column, body.name), *((c, getattr(body, c)) for c in columns)]
    return [(f"{section}[{index}].{c}", f"{title} {index + 1} - {_COLUMN_LABELS[c]}", v) for c, v in values if v]


@router.post("/{document_id}/rows", response_model=DocumentDetail, status_code=201)
def add_row(
    document_id: str,
    body: NewRow,
    ctx: AuthContext = Depends(require_role("admin", "reviewer")),
    db: Session = Depends(get_db),
) -> DocumentDetail:
    """Add a result the extraction missed. The empty machine value is what makes metrics count it as a miss."""
    audit.lock_chain(db)
    doc = _get_doc_scoped(db, document_id, ctx)
    if doc.status in PROCESSING_STATUSES:
        raise HTTPException(status_code=409, detail="Document is still processing")
    if doc.locked_by and doc.locked_by != ctx.user_id:
        raise HTTPException(status_code=409, detail="Document is locked by another user")
    extraction = _latest_extraction(db, document_id)
    if extraction is None:
        raise HTTPException(status_code=409, detail="Document has no extraction yet")
    if body.source_page and doc.page_count and body.source_page > doc.page_count:
        raise HTTPException(status_code=422, detail=f"The document has {doc.page_count} page(s)")

    existing = db.scalars(select(ExtractionField).where(ExtractionField.extraction_id == extraction.id)).all()
    added = _new_row_fields(body, list(existing))
    for path, label, value in added:
        field = ExtractionField(
            extraction_id=extraction.id,
            json_path=path,
            label=label,
            value=None,
            corrected_value=value,
            is_corrected=True,
            is_manual=True,
            source_page=body.source_page,
            issues=[],
        )
        db.add(field)
        db.flush()
        # Also a correction, so the four-eyes check sees whoever added it.
        db.add(
            Correction(
                organization_id=ctx.organization_id,
                document_id=doc.id,
                field_id=field.id,
                json_path=path,
                old_value=None,
                new_value=value,
                corrected_by=ctx.email,
            )
        )
    audit.record(
        db,
        event_type="row.added",
        action_type="correct",
        organization_id=ctx.organization_id,
        document_id=doc.id,
        actor=ctx.email,
        user_id=ctx.user_id,
        session_id=ctx.session_id,
        after={path: value for path, _, value in added},
        payload={"kind": body.kind, "source_page": body.source_page},
    )
    if body.kind == "lab":
        every = db.scalars(select(ExtractionField).where(ExtractionField.extraction_id == extraction.id)).all()
        coding.refresh(db, extraction, list(every), {path for path, _, _ in added})
    if doc.status in SIGNED_OFF_STATUSES:
        _reopen(db, doc, ctx)
    db.commit()
    return get_document(document_id, ctx, db)


def _record_reviewer_efficiency(db: Session, doc: Document, ctx: AuthContext) -> None:
    """Record review time (assignment -> validation) for ROI metrics."""
    assignment = db.scalars(
        select(DocumentAssignment)
        .where(DocumentAssignment.document_id == doc.id)
        .order_by(DocumentAssignment.created_at.desc())
        .limit(1)
    ).first()
    seconds: float | None = None
    if assignment is not None:
        seconds = (_now() - assignment.created_at).total_seconds()
    record_metric(
        db,
        organization_id=ctx.organization_id,
        event_type="document.review_time_seconds",
        document_id=doc.id,
        value=seconds,
        actor=ctx.email,
        payload={"assigned": assignment is not None},
    )
