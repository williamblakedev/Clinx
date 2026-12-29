from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .constants import (
    CORRECTION_REQUIRED_THRESHOLD,
    REVIEW_CONFIDENCE_THRESHOLD,
)


class FieldValue(BaseModel):
    """A single extracted value with confidence and precise source lineage."""

    model_config = ConfigDict(extra="ignore")

    value: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    source_page: int | None = None
    source_text: str | None = None
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)
    # Codes from pipeline/evidence.py explaining why this value needs a reviewer.
    issues: list[str] = Field(default_factory=list)
    # Where the value itself starts. Only used to tell repeats from duplicates, so it isn't stored.
    value_start: int | None = Field(default=None, exclude=True)
    # Where the value itself was found, and how it came to skip review or not. Stored on the field row instead.
    value_span: tuple[int, int] | None = Field(default=None, exclude=True)
    decision: dict = Field(default_factory=dict, exclude=True)


class Demographics(BaseModel):
    model_config = ConfigDict(extra="ignore")

    subject_id: FieldValue = Field(default_factory=FieldValue)
    age: FieldValue = Field(default_factory=FieldValue)
    sex: FieldValue = Field(default_factory=FieldValue)
    date_of_birth: FieldValue = Field(default_factory=FieldValue)


class Vital(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: FieldValue = Field(default_factory=FieldValue)
    value: FieldValue = Field(default_factory=FieldValue)
    unit: FieldValue = Field(default_factory=FieldValue)
    date: FieldValue = Field(default_factory=FieldValue)


class Lab(BaseModel):
    model_config = ConfigDict(extra="ignore")

    test_name: FieldValue = Field(default_factory=FieldValue)
    value: FieldValue = Field(default_factory=FieldValue)
    unit: FieldValue = Field(default_factory=FieldValue)
    reference_range: FieldValue = Field(default_factory=FieldValue)
    date: FieldValue = Field(default_factory=FieldValue)


class ClinicalRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    demographics: Demographics = Field(default_factory=Demographics)
    vitals: list[Vital] = Field(default_factory=list)
    labs: list[Lab] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# API schemas
# ---------------------------------------------------------------------------


class DocumentSummary(BaseModel):
    id: str
    organization_id: str = ""
    filename: str
    status: str
    page_count: int
    error: str | None = None
    assigned_to: str | None = None
    locked_by: str | None = None
    approved_by: str | None = None
    created_at: datetime
    updated_at: datetime


class SourceBox(BaseModel):
    """A place on a page, as fractions of its width and height. "value" is the value itself, "quote" the text around it."""

    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    kind: Literal["value", "quote"]


class FieldOut(BaseModel):
    id: str
    json_path: str
    label: str
    value: str | None
    corrected_value: str | None
    is_corrected: bool
    confidence: float
    source_page: int | None
    source_text: str | None = None
    char_start: int | None = None
    char_end: int | None = None
    review_required: bool = False
    correction_required: bool = False
    issues: list[str] = Field(default_factory=list)  # readable reasons, not codes
    is_manual: bool = False
    boxes: list[SourceBox] = Field(default_factory=list)
    decision: dict = Field(default_factory=dict)


class CodeCandidate(BaseModel):
    code: str
    name: str
    units: str = ""
    specimen: str = ""


class ResultCodeOut(BaseModel):
    """A lab row's standard code. Only an approved one is exported."""

    row_path: str
    status: Literal["suggested", "not_sure", "approved", "rejected"]
    source: Literal["search", "model", "memory", "reviewer", "assistant"]
    system: str = ""
    version: str = ""
    code: str | None = None
    display: str = ""
    evidence: dict = Field(default_factory=dict)
    candidates: list[CodeCandidate] = Field(default_factory=list)
    reason: str = ""
    model: str = ""
    converted_value: str | None = None
    converted_unit: str | None = None


class CodeDecision(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    row_path: str = Field(pattern=r"^labs\[\d+\]$")
    action: Literal["approve", "reject"]
    code: str | None = Field(default=None, max_length=32)  # None approves the suggested one
    # Approve: reuse for this name, unit and specimen in this organization. Reject: stop reusing it.
    remember: bool = True
    override: bool = False  # approve although the unit or specimen doesn't fit
    # The code the reviewer was looking at, so a suggestion that changed meanwhile isn't decided unseen.
    seen_code: str | None = None


class CodeSetOut(BaseModel):
    system: str
    version: str
    notice: str
    entry_count: int


class CodeMappingOut(BaseModel):
    id: str
    name: str
    unit: str
    specimen: str
    system: str
    version: str
    code: str
    display: str
    approved_by: str
    approved_at: datetime


class ExtractionRun(BaseModel):
    """What one extraction took. None where the provider reported nothing (or the price is unknown)."""

    answered_by: list[str] = Field(default_factory=list)
    llm_calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    llm_latency_ms: float | None = None


class DocumentDetail(DocumentSummary):
    model: str | None = None
    model_version: str | None = None
    prompt_version: str | None = None
    document_type: str | None = None
    extraction_method: str | None = None
    structured_json: dict = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    run: ExtractionRun | None = None
    fields: list[FieldOut] = Field(default_factory=list)
    codes: list[ResultCodeOut] = Field(default_factory=list)


class AssistantQueueItem(BaseModel):
    """A document with lab codes to decide. No filename: those often hold a patient's name."""

    document_id: str
    status: str
    results: int
    undecided: int


class AssistantCode(BaseModel):
    """Why one result has the code it has. The result's value and the patient's details are left out."""

    row_path: str
    test_name: str
    unit: str
    specimen: str | None
    status: str
    source: str
    code: str | None
    display: str
    reason: str
    unit_fits: bool | None
    specimen_fits: bool | None
    candidates: list[CodeCandidate]


class CodeProposal(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    row_path: str
    code: str = Field(min_length=1, max_length=32)
    reason: str = Field(min_length=1, max_length=300)


class FieldCorrection(BaseModel):
    field_id: str
    new_value: str | None = None
    # Reviewer checked a flagged value against the source and it is right as is.
    confirmed: bool = False


class CorrectionRequest(BaseModel):
    corrected_by: str = "pilot-user"
    corrections: list[FieldCorrection]
    validate: bool = True


class NewRow(BaseModel):
    """A result the extraction missed, typed in by a reviewer."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    kind: Literal["vital", "lab", "demographic"]
    # Vital type, lab test name, or the demographic field (subject_id, age, sex, date_of_birth).
    name: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=500)
    unit: str | None = Field(default=None, max_length=100)
    reference_range: str | None = Field(default=None, max_length=100)
    date: str | None = Field(default=None, max_length=50)
    source_page: int | None = Field(default=None, ge=1)


class ValidationBlocker(BaseModel):
    field_id: str
    json_path: str
    label: str
    reason: str


class AuditEntry(BaseModel):
    id: str
    document_id: str | None
    event_type: str
    actor: str
    payload: dict
    created_at: datetime
    action_type: str | None = None
    user_id: str | None = None
    session_id: str | None = None
    before: dict | None = None
    after: dict | None = None
    prev_hash: str | None = None
    entry_hash: str | None = None


# ---------------------------------------------------------------------------
# Auth / RBAC schemas
# ---------------------------------------------------------------------------


class LoginRequest(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    id: str
    organization_id: str
    email: str
    full_name: str
    role: str
    is_active: bool


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class CreateUserRequest(BaseModel):
    email: str
    password: str
    full_name: str = ""
    role: str = "viewer"


class UpdateUserRequest(BaseModel):
    role: str | None = None
    is_active: bool | None = None
    full_name: str | None = None


class AssignRequest(BaseModel):
    assigned_to: str


def field_routing_flags(confidence: float, has_value: bool) -> tuple[bool, bool]:
    """Return (review_required, correction_required) for a field."""
    if not has_value:
        return False, False
    review = confidence < REVIEW_CONFIDENCE_THRESHOLD
    correction = confidence < CORRECTION_REQUIRED_THRESHOLD
    return review, correction
