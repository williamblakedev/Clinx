import type {
  AccuracyReport,
  AuditEntry,
  CodeCandidate,
  CodeDecision,
  CodeSet,
  DocumentDetail,
  DocumentSummary,
  FieldCorrection,
  NewRow,
  ReviewerEfficiency,
  Role,
  User,
  ValidationBlocker,
} from "./types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

const TOKEN_KEY = "clinx_token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (typeof window === "undefined") return;
  if (token) window.localStorage.setItem(TOKEN_KEY, token);
  else window.localStorage.removeItem(TOKEN_KEY);
}

export class ValidationError extends Error {
  blockers: ValidationBlocker[];

  constructor(message: string, blockers: ValidationBlocker[]) {
    super(message);
    this.name = "ValidationError";
    this.blockers = blockers;
  }
}

/** The chosen code is for another unit or specimen. A reviewer can still use it for this one result. */
export class CodeConflictError extends Error {}

/** The server's own explanation if it gave one, otherwise the status. */
function reason(res: Response, text: string): string {
  try {
    const { detail } = JSON.parse(text);
    if (typeof detail === "string") return detail;
  } catch {
    // not JSON
  }
  return `${res.status} ${res.statusText}${text && `: ${text}`}`;
}

export class AuthError extends Error {
  constructor(message = "Not authenticated") {
    super(message);
    this.name = "AuthError";
  }
}

function authHeaders(extra?: Record<string, string>): Record<string, string> {
  const token = getToken();
  return {
    ...(extra ?? {}),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
}

async function handle<T>(res: Response): Promise<T> {
  if (res.status === 401) {
    setToken(null);
    throw new AuthError();
  }
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    if (res.status === 422) {
      try {
        const body = JSON.parse(text);
        const detail = body.detail;
        if (detail?.conflicts) throw new CodeConflictError(detail.message);
        if (detail?.blockers) {
          throw new ValidationError(
            detail.message ?? "Validation blocked",
            detail.blockers as ValidationBlocker[]
          );
        }
      } catch (e) {
        if (e instanceof ValidationError || e instanceof CodeConflictError) throw e;
      }
    }
    throw new Error(reason(res, text));
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

// --- Auth ---

export async function login(email: string, password: string): Promise<{ access_token: string; user: User }> {
  const res = await fetch(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  return handle(res);
}

export async function getMe(): Promise<User> {
  return handle(await fetch(`${API_BASE}/auth/me`, { headers: authHeaders(), cache: "no-store" }));
}

export async function listUsers(): Promise<User[]> {
  return handle(await fetch(`${API_BASE}/auth/users`, { headers: authHeaders(), cache: "no-store" }));
}

export async function createUser(body: {
  email: string;
  password: string;
  full_name: string;
  role: Role;
}): Promise<User> {
  return handle(
    await fetch(`${API_BASE}/auth/users`, {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(body),
    })
  );
}

export async function updateUser(
  id: string,
  body: { role?: Role; is_active?: boolean; full_name?: string }
): Promise<User> {
  return handle(
    await fetch(`${API_BASE}/auth/users/${id}`, {
      method: "PATCH",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(body),
    })
  );
}

// --- Documents ---

export async function listDocuments(): Promise<DocumentSummary[]> {
  return handle(await fetch(`${API_BASE}/documents`, { headers: authHeaders(), cache: "no-store" }));
}

export async function reviewQueue(params?: { status?: string; assignee?: string }): Promise<DocumentSummary[]> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status", params.status);
  if (params?.assignee) qs.set("assignee", params.assignee);
  const q = qs.toString();
  return handle(
    await fetch(`${API_BASE}/documents/queue${q ? `?${q}` : ""}`, {
      headers: authHeaders(),
      cache: "no-store",
    })
  );
}

export async function getDocument(id: string): Promise<DocumentDetail> {
  return handle(
    await fetch(`${API_BASE}/documents/${id}`, { headers: authHeaders(), cache: "no-store" })
  );
}

export async function uploadDocument(file: File): Promise<DocumentSummary> {
  const form = new FormData();
  form.append("file", file);
  return handle(
    await fetch(`${API_BASE}/documents`, { method: "POST", headers: authHeaders(), body: form })
  );
}

export async function submitCorrections(
  id: string,
  corrections: FieldCorrection[],
  options?: { correctedBy?: string; validate?: boolean }
): Promise<DocumentDetail> {
  return handle(
    await fetch(`${API_BASE}/documents/${id}/fields`, {
      method: "PUT",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        corrected_by: options?.correctedBy ?? "reviewer",
        corrections,
        validate: options?.validate ?? true,
      }),
    })
  );
}

export async function addRow(id: string, row: NewRow): Promise<DocumentDetail> {
  return handle(
    await fetch(`${API_BASE}/documents/${id}/rows`, {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(row),
    })
  );
}

export async function decideCode(id: string, decision: CodeDecision): Promise<DocumentDetail> {
  return handle(
    await fetch(`${API_BASE}/documents/${id}/codes`, {
      method: "PUT",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(decision),
    })
  );
}

export async function searchCodes(q: string, unit: string): Promise<CodeCandidate[]> {
  const params = new URLSearchParams({ q, unit });
  return handle(await fetch(`${API_BASE}/codes/search?${params}`, { headers: authHeaders() }));
}

export async function getCodeSet(): Promise<CodeSet | null> {
  return handle(await fetch(`${API_BASE}/codes/set`, { headers: authHeaders() }));
}

export async function reprocessDocument(id: string): Promise<DocumentSummary> {
  return handle(
    await fetch(`${API_BASE}/documents/${id}/reprocess`, { method: "POST", headers: authHeaders() })
  );
}

export async function assignDocument(id: string, assignedTo: string): Promise<DocumentSummary> {
  return handle(
    await fetch(`${API_BASE}/documents/${id}/assign`, {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ assigned_to: assignedTo }),
    })
  );
}

export async function lockDocument(id: string): Promise<DocumentSummary> {
  return handle(
    await fetch(`${API_BASE}/documents/${id}/lock`, { method: "POST", headers: authHeaders() })
  );
}

export async function unlockDocument(id: string): Promise<DocumentSummary> {
  return handle(
    await fetch(`${API_BASE}/documents/${id}/unlock`, { method: "POST", headers: authHeaders() })
  );
}

export async function approveDocument(id: string): Promise<DocumentSummary> {
  return handle(
    await fetch(`${API_BASE}/documents/${id}/approve`, { method: "POST", headers: authHeaders() })
  );
}

export async function deleteDocument(id: string): Promise<void> {
  return handle(
    await fetch(`${API_BASE}/documents/${id}`, { method: "DELETE", headers: authHeaders() })
  );
}

export async function getAuditTrail(id: string): Promise<AuditEntry[]> {
  return handle(
    await fetch(`${API_BASE}/documents/${id}/audit`, { headers: authHeaders(), cache: "no-store" })
  );
}

// --- Metrics ---

export async function getAccuracy(): Promise<AccuracyReport> {
  return handle(
    await fetch(`${API_BASE}/metrics/accuracy`, { headers: authHeaders(), cache: "no-store" })
  );
}

export async function getReviewerEfficiency(): Promise<ReviewerEfficiency> {
  return handle(
    await fetch(`${API_BASE}/metrics/reviewer-efficiency`, {
      headers: authHeaders(),
      cache: "no-store",
    })
  );
}

// --- URLs (authed downloads open in a new tab; token is attached for fetch-based ones) ---

export function documentFileUrl(id: string): string {
  return `${API_BASE}/documents/${id}/file`;
}

/** Fetch PDF bytes with auth (use for iframe/img; plain URLs cannot send Bearer tokens). */
export async function fetchDocumentFileBlob(id: string): Promise<Blob> {
  const res = await fetch(`${API_BASE}/documents/${id}/file`, {
    headers: authHeaders(),
  });
  if (res.status === 401) {
    setToken(null);
    throw new AuthError();
  }
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(reason(res, text));
  }
  return res.blob();
}

/** One page as a picture, for marking where a value came from. */
export async function fetchPageBlob(id: string, page: number): Promise<Blob> {
  const res = await fetch(`${API_BASE}/documents/${id}/pages/${page}`, { headers: authHeaders(), cache: "no-store" });
  if (!res.ok) await handle(res);
  return res.blob();
}

export async function downloadExport(id: string, format: "json" | "csv" | "fhir"): Promise<void> {
  const res = await fetch(`${API_BASE}/documents/${id}/export?format=${format}`, {
    headers: authHeaders(),
  });
  await triggerDownload(res, `${id}.${format === "fhir" ? "fhir.json" : format}`);
}

export async function downloadAudit(id: string, format: "json" | "pdf"): Promise<void> {
  const res = await fetch(`${API_BASE}/documents/${id}/audit/export?format=${format}`, {
    headers: authHeaders(),
  });
  await triggerDownload(res, `audit_${id}.${format}`);
}

async function triggerDownload(res: Response, filename: string): Promise<void> {
  if (res.status === 401) {
    setToken(null);
    throw new AuthError();
  }
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(reason(res, text));
  }
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}
