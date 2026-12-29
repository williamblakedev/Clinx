from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..auth.deps import AuthContext, require_role
from ..db import get_db
from ..export import build_csv, build_fhir_bundle, build_json
from ..models import (
    Document,
    DocumentStatus,
    Extraction,
    ExtractionField,
    Organization,
    ResultCode,
)

router = APIRouter(prefix="/documents", tags=["exports"])

EXPORTABLE_WITHOUT_APPROVAL = (
    DocumentStatus.VALIDATED,
    DocumentStatus.APPROVED,
    DocumentStatus.EXPORTED,
)
EXPORTABLE_WITH_APPROVAL = (DocumentStatus.APPROVED, DocumentStatus.EXPORTED)


@router.get("/{document_id}/export")
def export_document(
    document_id: str,
    format: str = Query(default="json", pattern="^(json|csv|fhir)$"),
    ctx: AuthContext = Depends(require_role("admin", "reviewer")),
    db: Session = Depends(get_db),
) -> Response:
    audit.lock_chain(db)  # don't export a document that is being reopened
    doc = db.get(Document, document_id)
    if doc is None or doc.organization_id != ctx.organization_id or doc.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Document not found")

    org = db.get(Organization, ctx.organization_id)
    require_approval = bool(org and org.require_approval)
    allowed = EXPORTABLE_WITH_APPROVAL if require_approval else EXPORTABLE_WITHOUT_APPROVAL
    if doc.status not in allowed:
        detail = (
            "Document must be approved before export"
            if require_approval
            else "Document must be validated before export"
        )
        raise HTTPException(status_code=409, detail=detail)

    ext = db.scalars(
        select(Extraction)
        .where(Extraction.document_id == doc.id)
        .order_by(Extraction.created_at.desc())
        .limit(1)
    ).first()
    if ext is None:
        raise HTTPException(status_code=409, detail="Document has no extraction")

    fields = db.scalars(
        select(ExtractionField).where(ExtractionField.extraction_id == ext.id)
    ).all()

    codes = {c.row_path: c for c in db.scalars(select(ResultCode).where(
        ResultCode.extraction_id == ext.id, ResultCode.status == "approved"))}

    if format == "csv":
        content = build_csv(doc, ext, list(fields), codes)
        media_type = "text/csv"
        body = content
        ext_name = "csv"
    elif format == "fhir":
        content = build_fhir_bundle(doc, ext, list(fields), codes)
        media_type = "application/fhir+json"
        body = json.dumps(content, indent=2, default=str)
        ext_name = "fhir.json"
    else:
        content = build_json(doc, ext, list(fields), codes)
        media_type = "application/json"
        body = json.dumps(content, indent=2, default=str)
        ext_name = "json"

    # Mark exported (terminal state) and audit the export.
    previously = doc.status
    doc.status = DocumentStatus.EXPORTED
    audit.record(
        db,
        event_type="document.exported",
        action_type="export",
        organization_id=ctx.organization_id,
        document_id=doc.id,
        actor=ctx.email,
        user_id=ctx.user_id,
        session_id=ctx.session_id,
        before={"status": previously},
        after={"status": DocumentStatus.EXPORTED, "format": format},
    )
    db.commit()

    return Response(
        content=body,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{doc.id}.{ext_name}"',
        },
    )
