/** Stands in for frontend/lib/api.ts. The app's components call these, and nothing leaves the browser. */
import type * as Real from "../../frontend/lib/api";
import type { ValidationBlocker } from "../../frontend/lib/types";
import { fileUrl } from "./data";
import { Blocked, Conflict, createStore, type DemoData } from "./store";

export class ValidationError extends Error {
  blockers: ValidationBlocker[];
  constructor(message: string, blockers: ValidationBlocker[]) {
    super(message);
    this.blockers = blockers;
  }
}
export class CodeConflictError extends Error {}
export class AuthError extends Error {}

let data: DemoData;
let store: ReturnType<typeof createStore>;
export function start(loaded: DemoData) {
  data = loaded;
  store = createStore(loaded);
}

async function run<T>(work: () => T): Promise<T> {
  try {
    return work();
  } catch (e) {
    if (e instanceof Blocked) throw new ValidationError(e.message, e.blockers);
    if (e instanceof Conflict) throw new CodeConflictError(e.message);
    throw e;
  }
}
async function blob(name: string): Promise<Blob> {
  const res = await fetch(fileUrl(name));
  if (!res.ok) throw new Error(`${name} didn't load (${res.status})`);
  return res.blob();
}

export const getDocument: typeof Real.getDocument = (id) => run(() => store.document(id));
export const getAuditTrail: typeof Real.getAuditTrail = (id) => run(() => store.audit(id));
export const submitCorrections: typeof Real.submitCorrections = (id, corrections, options) =>
  run(() => store.correct(id, corrections, options?.validate ?? true));
export const addRow: typeof Real.addRow = (id, row) => run(() => store.addRow(id, row));
export const decideCode: typeof Real.decideCode = (id, decision) => run(() => store.decideCode(id, decision));
export const searchCodes: typeof Real.searchCodes = (q) => run(() => store.searchCodes(q));
export const getCodeSet: typeof Real.getCodeSet = () => run(() => data.code_set);
export const fetchPageBlob: typeof Real.fetchPageBlob = (id, page) => blob(`${id}-${page}.webp`);
export const fetchDocumentFileBlob: typeof Real.fetchDocumentFileBlob = (id) => blob(`${id}.pdf`);
