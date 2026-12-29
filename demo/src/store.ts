/** The server's review rules, for one visitor in one browser tab. backend/app/routers is the real thing.
 *  No imports that need a browser or a bundler, so test/store.test.ts can run it in Node. */
import type { AuditEntry, CodeCandidate, CodeDecision, CodeSet, DocumentDetail, FieldCorrection, FieldOut, NewRow, ResultCode, ValidationBlocker } from "../../frontend/lib/types";

export interface Report { id: string; title: string; about: string; reader: string }
export interface SpotRow {
  name: string; read: string; printed: string; range: string | null;
  certainty: number | null; caught: boolean; issues: string[]; field_id: string;
}
/** `from` is the value that converted_value was worked out from. */
type Outcome = { conflicts: string[]; from: string; converted_value: string | null; converted_unit: string | null };
export interface DemoData {
  reports: Report[];
  documents: Record<string, DocumentDetail>;
  audit: Record<string, AuditEntry[]>;
  code_set: CodeSet;
  choices: Record<string, Record<string, Record<string, Outcome>>>;
  spot: { rows: SpotRow[]; skipped: number };
  hidden_note: { changed: string; from: string; to: string; dropped: string };
}

export class Blocked extends Error {
  blockers: ValidationBlocker[];
  constructor(blockers: ValidationBlocker[]) {
    super("Validation blocked: low-confidence fields must be corrected or confirmed");
    this.blockers = blockers;
  }
}
export class Conflict extends Error {}

const SIGNED_OFF = ["validated", "approved", "exported"];
const ROWS = {
  lab: { section: "labs", name: "test_name", title: "Lab", columns: ["value", "unit", "reference_range", "date"] },
  vital: { section: "vitals", name: "type", title: "Vital", columns: ["value", "unit", "date"] },
} as const;
const LABELS: Record<string, string> = {
  test_name: "Test", type: "Type", value: "Value", unit: "Unit", reference_range: "Reference Range", date: "Date",
  subject_id: "Subject ID", age: "Age", sex: "Sex", date_of_birth: "Date of Birth",
};

export function createStore(data: DemoData) {
  const documents = structuredClone(data.documents);
  const audit = structuredClone(data.audit);
  const who = "you";

  const find = (id: string): DocumentDetail => {
    const doc = documents[id];
    if (!doc) throw new Error("Document not found");
    return doc;
  };
  const record = (id: string, event_type: string, payload: Record<string, unknown> = {}) =>
    audit[id].push({ id: `${id}-${audit[id].length}`, document_id: id, event_type, actor: who, payload, created_at: new Date().toISOString() });
  const changedAfterSignOff = (doc: DocumentDetail) => {
    if (!SIGNED_OFF.includes(doc.status)) return;
    doc.status = "in_review";
    record(doc.id, "document.reopened");
  };
  // Codes were worked out for the names and units in these reports. A changed row gets its codes from there, or none.
  const outcomes = structuredClone(data.choices);
  const current = (doc: DocumentDetail, row: string, column: string) => {
    const f = doc.fields.find((x) => x.json_path === `${row}.${column}`);
    return f ? (f.is_corrected ? f.corrected_value : f.corrected_value ?? f.value) ?? "" : "";
  };
  const lookUp = (id: string, name: string, unit: string) => {
    const same = (c: ResultCode) => c.evidence.name?.toLowerCase() === name.toLowerCase() && c.evidence.unit === unit;
    for (const d of [id, ...Object.keys(data.documents)]) {
      const code = data.documents[d].codes.find(same);
      if (code) return { code, outcome: data.choices[d][code.row_path] ?? {} };
    }
    return null;
  };
  /** Conversions only move the decimal point, so the same move works for another value. */
  const convert = (doc: DocumentDetail, code: ResultCode) => {
    const o = code.code ? outcomes[doc.id]?.[code.row_path]?.[code.code] : undefined;
    const value = /^([<>]=?|≤|≥)?\s*(\d+(?:\.(\d+))?)$/.exec((code.evidence.value ?? "").trim());
    const moved = o?.converted_value && o.from ? Math.round(Math.log10(parseFloat(o.converted_value.replace(/^[<>]/, "")) / parseFloat(o.from.replace(/^[<>]/, "")))) : NaN;
    const ok = value && Number.isFinite(moved);
    code.converted_value = ok ? (value[1] ?? "") + (Number(value[2]) * 10 ** moved).toFixed(Math.max(0, (value[3]?.length ?? 0) - moved)) : null;
    code.converted_unit = ok ? o!.converted_unit : null;
  };
  /** A new row, or a new name or unit, needs a new decision. Returns the approved code this undid. */
  const codeAgain = (doc: DocumentDetail, row: string) => {
    if (!data.choices[doc.id]) return null;
    const at = doc.codes.findIndex((c) => c.row_path === row);
    const undone = at >= 0 && doc.codes[at].status === "approved" ? doc.codes[at].code : null;
    const name = current(doc, row, "test_name").trim(), unit = current(doc, row, "unit").trim();
    if (at >= 0) doc.codes.splice(at, 1);
    if (!name) return undone;
    const known = lookUp(doc.id, name, unit);
    (outcomes[doc.id] ??= {})[row] = structuredClone(known?.outcome ?? {});
    doc.codes.splice(at >= 0 ? at : doc.codes.length, 0, {
      row_path: row, status: "not_sure", source: "search", system: data.code_set.system, version: data.code_set.version, code: null, display: "",
      evidence: { name, unit, value: current(doc, row, "value").trim(), specimen: known?.code.evidence.specimen ?? null, mixed: known?.code.evidence.mixed ?? false, conflicts: [] },
      candidates: structuredClone(known?.code.candidates ?? []), model: "", converted_value: null, converted_unit: null,
      reason: known ? "Not coded yet: pick a code" : "This demo has no codes for that name and unit. The app would search all of LOINC",
    });
    return undone;
  };

  return {
    /** A report that was read live. It has no lab codes: this page has no code table to choose from. */
    add(doc: DocumentDetail, read: { characters: number; chunks: number }) {
      data.documents[doc.id] = doc;
      documents[doc.id] = structuredClone(doc);
      const model = doc.model_version ?? "model";
      const events: [string, string, Record<string, unknown>][] = [
        ["text.extracted", "system", { page_count: doc.page_count, method: doc.extraction_method, chars: read.characters }],
        ["extraction.completed", model, { model, field_count: doc.fields.length, chunk_count: read.chunks,
          review_required_fields: doc.fields.filter((f) => f.review_required).length }],
      ];
      audit[doc.id] = events.map(([event_type, actor, payload], n) => (
        { id: `${doc.id}-${n}`, document_id: doc.id, event_type, actor, payload, created_at: doc.created_at }));
    },
    document: (id: string) => structuredClone(find(id)),
    audit: (id: string) => structuredClone(audit[id] ?? []),

    correct(id: string, corrections: FieldCorrection[], validate: boolean): DocumentDetail {
      const doc = find(id);
      // Worked on as a copy, so a refused sign-off leaves nothing half saved, as on the server.
      const fields = structuredClone(doc.fields);
      const events: [string, Record<string, unknown>][] = [];
      const touched: FieldOut[] = [];
      let confirmed = 0;
      for (const c of corrections) {
        const f = fields.find((x) => x.id === c.field_id);
        if (!f) continue;
        const value = c.new_value?.trim() ? c.new_value : null;
        const same = value === (f.corrected_value || null);
        if (c.confirmed && (same || !(value || f.value)) && (f.review_required || f.correction_required)) {
          f.review_required = f.correction_required = false;
          events.push(["field.confirmed", { json_path: f.json_path }]);
          confirmed++;
        }
        if (same) continue;
        events.push(["field.corrected", { json_path: f.json_path, old_value: f.corrected_value, new_value: value }]);
        f.corrected_value = value;
        f.is_corrected = value !== f.value;
        touched.push(f);
      }
      if (validate) {
        const left = fields.filter((f) => f.correction_required && !f.is_corrected);
        if (left.length > 0) {
          throw new Blocked(left.map((f) => ({ field_id: f.id, json_path: f.json_path, label: f.label, reason: f.issues.join("; ") })));
        }
      }
      doc.fields = fields;
      for (const [type, payload] of events) record(id, type, payload);
      const rows = new Map<string, Set<string>>();
      for (const f of touched) {
        const m = /^(labs\[\d+\])\.(\w+)$/.exec(f.json_path);
        if (m) rows.set(m[1], (rows.get(m[1]) ?? new Set()).add(m[2]));
      }
      const undone: { row_path: string; code: string }[] = [];
      for (const [row, columns] of rows) {
        const code = doc.codes.find((c) => c.row_path === row);
        if (!code || columns.has("test_name") || columns.has("unit")) {
          const was = codeAgain(doc, row);
          if (was) undone.push({ row_path: row, code: was });
        } else if (columns.has("value")) {
          code.evidence.value = current(doc, row, "value").trim();
          if (code.status !== "rejected") convert(doc, code);
        }
      }
      if (undone.length > 0) record(id, "code.reset", { reason: "the test name or unit was corrected", approved: undone });
      if (touched.length > 0) changedAfterSignOff(doc);
      if (validate) {
        doc.status = "validated";
        record(id, "document.validated", { corrections_applied: touched.length, fields_confirmed: confirmed });
      } else if (touched.length > 0 || confirmed > 0) {
        record(id, "fields.saved", { corrections_applied: touched.length });
      }
      return structuredClone(doc);
    },

    addRow(id: string, row: NewRow): DocumentDetail {
      const doc = find(id);
      const made: [string, string, string][] = [];
      if (row.kind === "demographic") {
        const path = `demographics.${row.name}`;
        if (doc.fields.some((f) => f.json_path === path)) throw new Error("That field is already listed; correct it instead");
        made.push([path, LABELS[row.name], row.value]);
      } else {
        const kind = ROWS[row.kind];
        const used = doc.fields.map((f) => new RegExp(`^${kind.section}\\[(\\d+)\\]`).exec(f.json_path)).map((m) => (m ? Number(m[1]) : -1));
        const n = Math.max(-1, ...used) + 1;
        const add = (column: string, value?: string) =>
          value && made.push([`${kind.section}[${n}].${column}`, `${kind.title} ${n + 1} - ${LABELS[column]}`, value]);
        add(kind.name, row.name);
        for (const c of kind.columns) add(c, row[c]);
      }
      for (const [json_path, label, value] of made) {
        doc.fields.push({ id: `${id}-added-${doc.fields.length}`, json_path, label, value: null, corrected_value: value, is_corrected: true,
          confidence: 0, source_page: row.source_page ?? null, source_text: null, char_start: null, char_end: null, review_required: false,
          correction_required: false, issues: [], is_manual: true, boxes: [], decision: {} });
      }
      record(id, "row.added", { name: row.name });
      if (row.kind === "lab") codeAgain(doc, made[0][0].split(".")[0]);
      changedAfterSignOff(doc);
      return structuredClone(doc);
    },

    decideCode(id: string, d: CodeDecision): DocumentDetail {
      const doc = find(id);
      const code = doc.codes.find((c) => c.row_path === d.row_path);
      if (!code) throw new Error("That result has no code to review");
      if (d.action === "reject") {
        Object.assign(code, { status: "rejected", source: "reviewer", reason: "", converted_value: null, converted_unit: null });
      } else {
        const wanted = d.code ?? code.code;
        const entry = code.candidates.find((c) => c.code === wanted);
        const outcome = wanted ? outcomes[id]?.[d.row_path]?.[wanted] : undefined;
        if (!entry || !outcome) throw new Error("This demo hasn't worked out that code for this result. Pick one from its own list");
        if (outcome.conflicts.length > 0 && !d.override) throw new Conflict(outcome.conflicts.join("; "));
        Object.assign(code, { status: "approved", source: "reviewer", reason: "", system: data.code_set.system, version: data.code_set.version,
          code: entry.code, display: entry.name });
        code.evidence.conflicts = outcome.conflicts;
        convert(doc, code);
      }
      record(id, `code.${code.status}`, { row_path: d.row_path, code: code.code });
      changedAfterSignOff(doc);
      return structuredClone(doc);
    },

    /** Only the codes already offered somewhere in the demo: the full table stays on the server. */
    searchCodes(q: string): CodeCandidate[] {
      const words = q.toLowerCase().split(/\s+/).filter(Boolean);
      const all = new Map(Object.values(data.documents).flatMap((d) => d.codes.flatMap((c) => c.candidates.map((x) => [x.code, x] as const))));
      return [...all.values()].filter((c) => words.every((w) => `${c.code} ${c.name}`.toLowerCase().includes(w))).slice(0, 20);
    },
  };
}
