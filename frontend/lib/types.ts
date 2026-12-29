export type DocumentStatus =
  | "uploaded"
  | "processing"
  | "extracting_text"
  | "extracting_structured"
  | "completed" // legacy alias
  | "extracted" // legacy alias
  | "ready_for_review"
  | "in_review"
  | "validated"
  | "approved"
  | "exported"
  | "failed";

/** "assistant" is an AI assistant's login (mcp_server/). It can only suggest lab codes and can't use these screens. */
export type Role = "admin" | "reviewer" | "viewer" | "assistant";

export interface User {
  id: string;
  organization_id: string;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
}

export interface DocumentSummary {
  id: string;
  organization_id: string;
  filename: string;
  status: DocumentStatus;
  page_count: number;
  error: string | null;
  assigned_to: string | null;
  locked_by: string | null;
  approved_by: string | null;
  created_at: string;
  updated_at: string;
}

/** A place on a page, as fractions of its width and height. */
export interface SourceBox {
  page: number;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  kind: "value" | "quote";
}

/** Why a value skipped review or didn't. The checks are only there for results read from a scan. */
export interface ReviewDecision {
  skips_review?: boolean;
  version?: string;
  ocr_confidence?: number;
  reads_agree?: boolean;
  decimals_match?: boolean;
}

export interface FieldOut {
  id: string;
  json_path: string;
  label: string;
  value: string | null;
  corrected_value: string | null;
  is_corrected: boolean;
  confidence: number;
  source_page: number | null;
  source_text: string | null;
  char_start: number | null;
  char_end: number | null;
  review_required: boolean;
  correction_required: boolean;
  /** Readable reasons this value needs a reviewer. */
  issues: string[];
  /** Added by a reviewer because the extraction missed it. */
  is_manual: boolean;
  /** Empty for documents processed before positions were kept. */
  boxes: SourceBox[];
  decision: ReviewDecision;
}

export interface ExtractionRun {
  answered_by: string[];
  llm_calls: number;
  input_tokens: number | null;
  output_tokens: number | null;
  /** null = the model's price isn't known */
  cost_usd: number | null;
  llm_latency_ms: number | null;
}

export interface CodeCandidate {
  code: string;
  name: string;
  units: string;
  specimen: string;
}

export interface ResultCode {
  row_path: string;
  status: "suggested" | "not_sure" | "approved" | "rejected";
  source: "search" | "model" | "memory" | "reviewer" | "assistant";
  system: string;
  version: string;
  code: string | null;
  display: string;
  evidence: { name?: string; value?: string; unit?: string; specimen?: string | null; mixed?: boolean; conflicts?: string[]; search_agrees?: boolean };
  candidates: CodeCandidate[];
  reason: string;
  model: string;
  /** The value in the code's usual unit. The reported value is never replaced. */
  converted_value: string | null;
  converted_unit: string | null;
}

export interface CodeDecision {
  row_path: string;
  action: "approve" | "reject";
  code?: string;
  /** The code on screen. The server refuses if it changed since. */
  seen_code?: string | null;
  remember?: boolean;
  override?: boolean;
}

export interface CodeSet {
  system: string;
  version: string;
  notice: string;
  entry_count: number;
}

export interface NewRow {
  kind: "vital" | "lab" | "demographic";
  name: string;
  value: string;
  unit?: string;
  reference_range?: string;
  date?: string;
  source_page?: number;
}

export interface DocumentDetail extends DocumentSummary {
  model: string | null;
  model_version: string | null;
  prompt_version: string | null;
  document_type: string | null;
  extraction_method: string | null;
  structured_json: Record<string, unknown>;
  warnings: string[];
  run: ExtractionRun | null;
  fields: FieldOut[];
  codes: ResultCode[];
}

export interface AuditEntry {
  id: string;
  document_id: string | null;
  event_type: string;
  actor: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface FieldCorrection {
  field_id: string;
  new_value: string | null;
  confirmed?: boolean;
}

export interface ValidationBlocker {
  field_id: string;
  json_path: string;
  label: string;
  reason: string;
}

export interface AccuracyBucket {
  document_type?: string;
  total_fields: number;
  exact_match: number;
  missing: number;
  incorrect: number;
  severity: { none: number; minor: number; major: number };
  exact_match_accuracy: number;
  missing_rate: number;
  incorrect_rate: number;
  semantic_accuracy: number | null;
}

export interface AccuracyReport {
  overall: AccuracyBucket;
  by_document_type: AccuracyBucket[];
  documents_considered: number;
}

export interface ReviewerEfficiency {
  documents_validated: number;
  avg_review_seconds: number;
  avg_processing_ms: number;
  reviewers: {
    reviewer: string;
    documents: number;
    total_seconds: number;
    avg_seconds_per_doc: number;
  }[];
}

export const REVIEW_THRESHOLD = 0.7;
export const CORRECTION_THRESHOLD = 0.4;

const REVIEWABLE: DocumentStatus[] = [
  "completed",
  "extracted",
  "ready_for_review",
  "in_review",
  "validated",
  "approved",
  "exported",
];

export function isReviewable(status: DocumentStatus): boolean {
  return REVIEWABLE.includes(status);
}

export function isProcessing(status: DocumentStatus): boolean {
  return (
    status === "uploaded" ||
    status === "processing" ||
    status === "extracting_text" ||
    status === "extracting_structured"
  );
}
