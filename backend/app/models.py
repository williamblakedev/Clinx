import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .constants import ROLE_VIEWER
from .db import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class DocumentStatus:
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    EXTRACTING_TEXT = "extracting_text"
    EXTRACTING_STRUCTURED = "extracting_structured"
    # Phase 2 lifecycle (was: completed -> ready_for_review).
    READY_FOR_REVIEW = "ready_for_review"
    IN_REVIEW = "in_review"
    VALIDATED = "validated"
    APPROVED = "approved"
    EXPORTED = "exported"
    FAILED = "failed"

    # Legacy aliases kept for any in-flight / pre-migration rows.
    COMPLETED = READY_FOR_REVIEW
    EXTRACTED = READY_FOR_REVIEW


# ---------------------------------------------------------------------------
# Phase 2: multi-tenancy, auth, workflow
# ---------------------------------------------------------------------------


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(256))
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    # Per-org model routing overrides (nullable -> fall back to global default).
    llm_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    llm_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    default_mode: Mapped[str] = mapped_column(String(16), default="cloud")  # cloud | onprem
    require_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Role(Base):
    """Seeded reference table for the three RBAC roles."""

    __tablename__ = "roles"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    description: Mapped[str] = mapped_column(String(256), default="")


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("organization_id", "email", name="uq_user_org_email"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    email: Mapped[str] = mapped_column(String(256), index=True)
    hashed_password: Mapped[str] = mapped_column(String(256))
    full_name: Mapped[str] = mapped_column(String(256), default="")
    role: Mapped[str] = mapped_column(String(32), default=ROLE_VIEWER)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DocumentAssignment(Base):
    __tablename__ = "document_assignments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    organization_id: Mapped[str] = mapped_column(String(36), index=True)
    assigned_to: Mapped[str] = mapped_column(String(36), index=True)
    assigned_by: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class MetricsEvent(Base):
    """Append-only stream of measurable events for ROI / accuracy analytics."""

    __tablename__ = "metrics_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(String(36), index=True)
    document_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    actor: Mapped[str] = mapped_column(String(128), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SchemaVersion(Base):
    """Single-row table tracking the applied lightweight migration version."""

    __tablename__ = "schema_version"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    version: Mapped[int] = mapped_column(Integer, default=0)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# ---------------------------------------------------------------------------
# Core domain (Phase 1 + Phase 2 columns)
# ---------------------------------------------------------------------------


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    filename: Mapped[str] = mapped_column(String(512))
    content_type: Mapped[str] = mapped_column(String(128), default="application/pdf")
    object_key: Mapped[str] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(32), default=DocumentStatus.UPLOADED, index=True)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Workflow / collaboration.
    assigned_to: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    locked_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Per-document model routing override.
    llm_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    llm_model: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # Soft delete (hard purge handled by retention job).
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    extractions: Mapped[list["Extraction"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class Extraction(Base):
    """One machine extraction run for a document."""

    __tablename__ = "extractions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    # Idempotency key: dedupe retried Celery runs (unique).
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    model: Mapped[str] = mapped_column(String(128))
    model_version: Mapped[str] = mapped_column(String(128), default="")
    prompt_version: Mapped[str] = mapped_column(String(32), default="")
    extraction_schema_version: Mapped[str] = mapped_column(String(16), default="")
    document_type: Mapped[str] = mapped_column(String(64), default="unknown")
    extraction_method: Mapped[str] = mapped_column(String(32), default="text")  # text | ocr | hybrid
    raw_text: Mapped[str] = mapped_column(Text, default="")
    structured_json: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Document-level problems shown to the reviewer, such as a section that could not be read.
    warnings: Mapped[list] = mapped_column(JSONB, default=list)
    # One entry per provider call: model that answered, tokens, cost, latency, outcome. No document text.
    llm_calls: Mapped[list] = mapped_column(JSONB, default=list)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)  # None = price unknown
    llm_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    document: Mapped["Document"] = relationship(back_populates="extractions")
    fields: Mapped[list["ExtractionField"]] = relationship(
        back_populates="extraction", cascade="all, delete-orphan"
    )


class ExtractionField(Base):
    """A single extracted field with confidence + source lineage."""

    __tablename__ = "extraction_fields"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    extraction_id: Mapped[str] = mapped_column(
        ForeignKey("extractions.id", ondelete="CASCADE"), index=True
    )
    json_path: Mapped[str] = mapped_column(String(256))
    label: Mapped[str] = mapped_column(String(256))
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review_required: Mapped[bool] = mapped_column(Boolean, default=False)
    correction_required: Mapped[bool] = mapped_column(Boolean, default=False)
    corrected_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_corrected: Mapped[bool] = mapped_column(default=False)
    issues: Mapped[list] = mapped_column(JSONB, default=list)  # codes from pipeline/evidence.py
    is_manual: Mapped[bool] = mapped_column(Boolean, default=False)  # added by a reviewer, missed by the model
    boxes: Mapped[list] = mapped_column(JSONB, default=list)  # where the value and its quote are on the page
    decision: Mapped[dict] = mapped_column(JSONB, default=dict)  # why it skipped review or not (pipeline/review.py)

    extraction: Mapped["Extraction"] = relationship(back_populates="fields")


class Correction(Base):
    __tablename__ = "corrections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(String(36), index=True, default="")
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    field_id: Mapped[str] = mapped_column(String(36), index=True)
    json_path: Mapped[str] = mapped_column(String(256))
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    corrected_by: Mapped[str] = mapped_column(String(128), default="pilot-user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CodeSet(Base):
    """One imported release of a code system. Shared by every organization; holds no patient data."""

    __tablename__ = "code_sets"
    __table_args__ = (UniqueConstraint("system", "version", name="uq_code_set_version"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    system: Mapped[str] = mapped_column(String(32))  # loinc
    version: Mapped[str] = mapped_column(String(32))
    notice: Mapped[str] = mapped_column(Text, default="")  # the licence requires showing this
    entry_count: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)  # the release new results are coded with
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CodeEntry(Base):
    """One code in a release, as published, plus the search index built from its names."""

    __tablename__ = "code_entries"
    __table_args__ = (
        UniqueConstraint("code_set_id", "code", name="uq_code_entry"),
        Index("ix_code_entries_search", "search", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code_set_id: Mapped[str] = mapped_column(ForeignKey("code_sets.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(Text)  # long common name
    short_name: Mapped[str] = mapped_column(Text, default="")
    component: Mapped[str] = mapped_column(Text, default="")
    property: Mapped[str] = mapped_column(String(64), default="")
    timing: Mapped[str] = mapped_column(String(64), default="")
    specimen: Mapped[str] = mapped_column(String(128), default="")
    scale: Mapped[str] = mapped_column(String(32), default="")
    method: Mapped[str] = mapped_column(Text, default="")
    units: Mapped[str] = mapped_column(Text, default="")  # example UCUM units
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")
    rank: Mapped[int] = mapped_column(Integer, default=0)  # how common the test is, 1 = most; 0 = not ranked
    search: Mapped[str] = mapped_column(TSVECTOR)


class ResultCode(Base):
    """The standard code for one lab row. Sits beside the extracted values and never replaces them."""

    __tablename__ = "result_codes"
    __table_args__ = (UniqueConstraint("extraction_id", "row_path", name="uq_result_code_row"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(String(36), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    extraction_id: Mapped[str] = mapped_column(ForeignKey("extractions.id", ondelete="CASCADE"), index=True)
    row_path: Mapped[str] = mapped_column(String(64))  # labs[3]
    status: Mapped[str] = mapped_column(String(16))  # suggested | not_sure | approved | rejected
    source: Mapped[str] = mapped_column(String(16))  # search | model | memory | reviewer | assistant
    system: Mapped[str] = mapped_column(String(32), default="")
    version: Mapped[str] = mapped_column(String(32), default="")
    code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    display: Mapped[str] = mapped_column(Text, default="")
    # What the choice was based on: the test name, unit and specimen it was given, and how each check came out.
    evidence: Mapped[dict] = mapped_column(JSONB, default=dict)
    candidates: Mapped[list] = mapped_column(JSONB, default=list)
    reason: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    converted_value: Mapped[str | None] = mapped_column(String(64), nullable=True)
    converted_unit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CodeMapping(Base):
    """A name, unit and specimen that a person in this organization approved a code for, reused on later documents."""

    __tablename__ = "code_mappings"
    __table_args__ = (
        Index("uq_code_mapping_live", "organization_id", "name_key", "unit_key", "specimen", unique=True,
              postgresql_where=text("revoked_at IS NULL")),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str] = mapped_column(String(36), index=True)
    name_key: Mapped[str] = mapped_column(String(256))
    unit_key: Mapped[str] = mapped_column(String(64), default="")
    specimen: Mapped[str] = mapped_column(String(32), default="")
    system: Mapped[str] = mapped_column(String(32))
    version: Mapped[str] = mapped_column(String(32))
    code: Mapped[str] = mapped_column(String(32))
    display: Mapped[str] = mapped_column(Text, default="")
    approved_by: Mapped[str] = mapped_column(String(36))
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    revoked_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    organization_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    document_id: Mapped[str | None] = mapped_column(String(36), index=True, nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    action_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor: Mapped[str] = mapped_column(String(128), default="system")
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    before: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Tamper-evidence hash chain (per the append-only audit_log).
    prev_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entry_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
