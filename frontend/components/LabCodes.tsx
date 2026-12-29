"use client";

import { CodeConflictError, decideCode, getCodeSet, searchCodes } from "@/lib/api";
import type { CodeCandidate, DocumentDetail, ResultCode } from "@/lib/types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

const STATUS: Record<ResultCode["status"], [string, string]> = {
  suggested: ["check suggestion", "bg-amber-100 text-amber-800"],
  not_sure: ["not coded", "bg-slate-100 text-slate-600"],
  approved: ["approved", "bg-emerald-100 text-emerald-800"],
  rejected: ["rejected", "bg-rose-100 text-rose-700"],
};
const SOURCE: Record<ResultCode["source"], string> = {
  search: "",
  model: "suggested by the model",
  memory: "reused from an approved mapping",
  reviewer: "chosen by a reviewer",
  assistant: "suggested by an AI assistant",
};

function CodeRow({ doc, code, disabled }: { doc: DocumentDetail; code: ResultCode; disabled: boolean }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [term, setTerm] = useState("");
  const [remember, setRemember] = useState(true);
  const { name, value, unit, specimen } = code.evidence;

  const search = useQuery({
    queryKey: ["code-search", term, unit],
    queryFn: () => searchCodes(term, unit ?? ""),
    enabled: open && term.trim().length > 1,
  });
  const decide = useMutation({
    mutationFn: (d: { action: "approve" | "reject"; code?: string; override?: boolean }) =>
      decideCode(doc.id, { row_path: code.row_path, remember, seen_code: code.code, ...d }),
    onSuccess: (updated) => {
      setOpen(false);
      setTerm("");
      queryClient.setQueryData(["document", doc.id], updated);
      queryClient.invalidateQueries({ queryKey: ["audit", doc.id] });
      queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  const [label, colour] = STATUS[code.status];
  const options: CodeCandidate[] = term.trim().length > 1 ? search.data ?? [] : code.candidates;
  const busy = disabled || decide.isPending;
  const link = "text-[11px] font-medium text-brand-600 hover:underline disabled:cursor-not-allowed disabled:opacity-50";

  return (
    <li className="rounded-lg border border-slate-100 p-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-medium text-slate-800">
          {name}{" "}
          <span className="font-normal text-slate-500">
            {value} {unit}
            {code.converted_value && ` = ${code.converted_value} ${code.converted_unit}`}
            {specimen && ` · ${specimen}`}
          </span>
        </span>
        <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${colour}`}>{label}</span>
      </div>
      {code.code && (
        <p className={`mt-1 text-xs ${code.status === "rejected" ? "text-slate-400 line-through" : "text-slate-700"}`}>
          <span className="font-mono">{code.code}</span> {code.display}{" "}
          <span className="text-slate-400">
            ({code.system.toUpperCase()} {code.version})
          </span>
        </p>
      )}
      <p className="mt-1 text-[11px] text-slate-500">
        {[SOURCE[code.source], code.reason].filter(Boolean).join(": ")}
      </p>
      {(code.evidence.conflicts ?? []).map((c) => (
        <p key={c} className="mt-1 text-[11px] font-medium text-rose-600">{c}</p>
      ))}
      <div className="mt-1.5 flex flex-wrap items-center gap-3">
        {code.status === "suggested" && (
          <button type="button" className={link} disabled={busy} onClick={() => decide.mutate({ action: "approve" })}>
            Approve
          </button>
        )}
        {code.code && code.status !== "rejected" && (
          <button type="button" className={link} disabled={busy} onClick={() => decide.mutate({ action: "reject" })}>
            Reject
          </button>
        )}
        <button type="button" className={link} disabled={busy} aria-expanded={open} onClick={() => setOpen(!open)}>
          {code.code ? "Choose another code" : "Choose a code"}
        </button>
        {code.evidence.mixed ? (
          <span className="text-[11px] text-slate-500">Not saved for later: this document has several kinds of specimen</span>
        ) : (
          <label className="flex items-center gap-1 text-[11px] text-slate-500">
            <input type="checkbox" checked={remember} disabled={busy} onChange={(e) => setRemember(e.target.checked)} />
            Apply to later documents too
          </label>
        )}
      </div>
      {open && (
        <div className="mt-2 rounded-md bg-slate-50 p-2">
          <input
            aria-label={`Search codes for ${name}`}
            placeholder="Search by name or code"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
            className="w-full rounded-md border border-slate-200 px-2.5 py-1.5 text-sm"
          />
          <ul className="mt-2 space-y-1">
            {options.map((c) => (
              <li key={c.code}>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => decide.mutate({ action: "approve", code: c.code })}
                  className="w-full rounded px-2 py-1 text-left text-xs text-slate-700 hover:bg-white disabled:opacity-50"
                >
                  <span className="font-mono">{c.code}</span> {c.name}
                </button>
              </li>
            ))}
            {options.length === 0 && !search.isFetching && <li className="px-2 text-xs text-slate-500">No codes found</li>}
          </ul>
        </div>
      )}
      {decide.isError && (
        <p role="alert" className="mt-1 text-[11px] text-rose-600">
          {(decide.error as Error).message}{" "}
          {decide.error instanceof CodeConflictError && decide.variables && (
            <button
              type="button"
              className={link}
              disabled={busy}
              onClick={() => decide.mutate({ ...decide.variables!, override: true })}
            >
              Use it for this result anyway
            </button>
          )}
        </p>
      )}
    </li>
  );
}

export function LabCodes({ doc, canWrite, disabledReason }: {
  doc: DocumentDetail;
  canWrite: boolean;
  disabledReason?: string;
}) {
  const { data: set } = useQuery({ queryKey: ["code-set"], queryFn: getCodeSet });
  if (doc.codes.length === 0) return null;
  // Doubtful ones first: no code, then a suggestion that wasn't the best search result, then the rest.
  const doubt = (c: ResultCode) =>
    c.status === "not_sure" ? 0 : c.status !== "suggested" ? 3 : c.evidence.search_agrees === false ? 1 : 2;
  const ordered = [...doc.codes].sort((a, b) => doubt(a) - doubt(b));
  const waiting = doc.codes.filter((c) => c.status === "suggested" || c.status === "not_sure").length;
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4">
      <h2 className="text-sm font-semibold text-slate-700">
        Standard codes
        <span className="ml-2 text-xs font-normal text-slate-500">
          {waiting > 0 ? `${waiting} of ${doc.codes.length} to decide` : "all decided"} · only approved codes are exported
        </span>
      </h2>
      {canWrite && disabledReason && <p className="mt-1 text-xs text-amber-700">{disabledReason}</p>}
      <ul className="mt-3 space-y-2">
        {ordered.map((c) => (
          <CodeRow key={c.row_path} doc={doc} code={c} disabled={!canWrite || !!disabledReason} />
        ))}
      </ul>
      {set && <p className="mt-3 text-[10px] text-slate-400">{set.notice}</p>}
    </section>
  );
}
