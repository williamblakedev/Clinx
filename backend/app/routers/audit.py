from __future__ import annotations

import io
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit as audit_mod
from ..auth.deps import AuthContext, get_current_user, require_role
from ..db import get_db
from ..models import AuditLog, Document
from ..schemas import AuditEntry

router = APIRouter(prefix="/documents", tags=["audit"])
org_router = APIRouter(prefix="/audit", tags=["audit"])


def _entry(r: AuditLog) -> AuditEntry:
    return AuditEntry(
        id=r.id,
        document_id=r.document_id,
        event_type=r.event_type,
        actor=r.actor,
        payload=r.payload,
        created_at=r.created_at,
        action_type=r.action_type,
        user_id=r.user_id,
        session_id=r.session_id,
        before=r.before,
        after=r.after,
        prev_hash=r.prev_hash,
        entry_hash=r.entry_hash,
    )


def _scoped_doc(db: Session, document_id: str, ctx: AuthContext) -> Document:
    doc = db.get(Document, document_id)
    if doc is None or doc.organization_id != ctx.organization_id:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


@router.get("/{document_id}/audit", response_model=list[AuditEntry])
def get_audit_trail(
    document_id: str,
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[AuditEntry]:
    _scoped_doc(db, document_id, ctx)
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.document_id == document_id)
        .order_by(AuditLog.created_at.asc())
    ).all()
    return [_entry(r) for r in rows]


def _render_pdf(title: str, rows: list[AuditLog]) -> bytes:
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.units import inch
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    width, height = letter
    y = height - inch

    c.setFont("Helvetica-Bold", 14)
    c.drawString(inch, y, title)
    y -= 0.4 * inch
    c.setFont("Helvetica", 8)

    for r in rows:
        line = (
            f"{r.created_at.isoformat()}  {r.event_type}  by {r.actor}"
            f"  [{(r.entry_hash or '')[:12]}]"
        )
        c.drawString(inch, y, line[:110])
        y -= 0.18 * inch
        if r.before or r.after:
            detail = f"    before={json.dumps(r.before)} after={json.dumps(r.after)}"
            c.drawString(inch, y, detail[:110])
            y -= 0.18 * inch
        if y < inch:
            c.showPage()
            c.setFont("Helvetica", 8)
            y = height - inch

    c.showPage()
    c.save()
    return buf.getvalue()


@router.get("/{document_id}/audit/export")
def export_document_audit(
    document_id: str,
    format: str = Query(default="json", pattern="^(json|pdf)$"),
    ctx: AuthContext = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    doc = _scoped_doc(db, document_id, ctx)
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.document_id == document_id)
        .order_by(AuditLog.created_at.asc())
    ).all()

    if format == "pdf":
        pdf = _render_pdf(f"Audit Report - {doc.filename}", rows)
        return Response(
            content=pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="audit_{document_id}.pdf"'},
        )

    verification = audit_mod.verify_chain(db, ctx.organization_id)
    body = {
        "document_id": document_id,
        "verification": verification,
        "entries": [_entry(r).model_dump() for r in rows],
    }
    return Response(
        content=json.dumps(body, default=str, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="audit_{document_id}.json"'},
    )


@org_router.get("/verify")
def verify_audit_chain(
    ctx: AuthContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> dict:
    return audit_mod.verify_chain(db, ctx.organization_id)


@org_router.get("/export")
def export_org_audit(
    format: str = Query(default="json", pattern="^(json|pdf)$"),
    ctx: AuthContext = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> Response:
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.organization_id == ctx.organization_id)
        .order_by(AuditLog.created_at.asc())
    ).all()

    if format == "pdf":
        pdf = _render_pdf("Organization Audit Report", rows)
        return Response(
            content=pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": 'attachment; filename="audit_org.pdf"'},
        )

    body = {
        "organization_id": ctx.organization_id,
        "verification": audit_mod.verify_chain(db, ctx.organization_id),
        "entries": [_entry(r).model_dump() for r in rows],
    }
    return Response(
        content=json.dumps(body, default=str, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="audit_org.json"'},
    )
