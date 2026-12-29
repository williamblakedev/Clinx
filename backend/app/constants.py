"""Shared thresholds for confidence-based routing."""

REVIEW_CONFIDENCE_THRESHOLD = 0.7
CORRECTION_REQUIRED_THRESHOLD = 0.4
PROMPT_VERSION = "v2.4"

SECTION_FIRST_TYPES = frozenset({"discharge_summary", "patient_report"})

# --- Phase 2 ---

# Internal ClinicalRecord shape; stored on each Extraction row.
EXTRACTION_SCHEMA_VERSION = "1.1"
# Per-format export contract (json/csv/fhir); embedded in every export envelope.
EXPORT_SCHEMA_VERSION = "1.2"

# Latest schema_version migration target (see migrations.py).
SCHEMA_VERSION = 6

# Stable id for the seeded default organization so backfill is deterministic.
DEFAULT_ORG_ID = "00000000-0000-0000-0000-000000000001"

# RBAC roles.
ROLE_ADMIN = "admin"
ROLE_REVIEWER = "reviewer"
ROLE_VIEWER = "viewer"
# A login for an AI assistant (mcp_server/). It can suggest lab codes and nothing else: get_current_user refuses it, so
# every route is closed to it unless the route asks for the assistant by name.
ROLE_ASSISTANT = "assistant"
ROLES = (ROLE_ADMIN, ROLE_REVIEWER, ROLE_VIEWER, ROLE_ASSISTANT)
