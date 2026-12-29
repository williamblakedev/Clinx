"use client";

import { addRow } from "@/lib/api";
import type { DocumentDetail, NewRow } from "@/lib/types";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

const DEMOGRAPHICS: Record<string, string> = {
  subject_id: "Subject ID",
  age: "Age",
  sex: "Sex",
  date_of_birth: "Date of Birth",
};
const INPUT =
  "w-full rounded-md border border-slate-200 px-2.5 py-1.5 text-sm text-slate-900 focus:border-brand-500 focus:outline-none focus:ring-1 focus:ring-brand-500";

type Column = "name" | "value" | "unit" | "reference_range" | "date" | "source_page";
const LABELS: Record<Column, string> = {
  name: "Name",
  value: "Value",
  unit: "Unit",
  reference_range: "Reference range",
  date: "Date",
  source_page: "Page",
};
const COLUMNS: Record<NewRow["kind"], Column[]> = {
  lab: ["name", "value", "unit", "reference_range", "date", "source_page"],
  vital: ["name", "value", "unit", "date", "source_page"],
  demographic: ["value", "source_page"],
};

/** Lets a reviewer add a result the extraction missed. */
export function AddRowForm({ doc, disabledReason }: { doc: DocumentDetail; disabledReason?: string }) {
  const queryClient = useQueryClient();
  const missing = Object.keys(DEMOGRAPHICS).filter(
    (k) => !doc.fields.some((f) => f.json_path === `demographics.${k}`)
  );
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<NewRow["kind"]>("lab");
  const [demographic, setDemographic] = useState("");
  const [values, setValues] = useState<Partial<Record<Column, string>>>({});

  const mutation = useMutation({
    mutationFn: (row: NewRow) => addRow(doc.id, row),
    onSuccess: (updated) => {
      setValues({});
      setDemographic("");
      setOpen(false);
      queryClient.setQueryData(["document", doc.id], updated);
      queryClient.invalidateQueries({ queryKey: ["audit", doc.id] });
      queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  const text = (c: Column) => values[c]?.trim() || undefined;
  const name = kind === "demographic" ? demographic || missing[0] : text("name");
  const ready = !!name && !!text("value") && !mutation.isPending;

  const submit = () => {
    if (!ready) return;
    const row: NewRow = { kind, name: name!, value: text("value")! };
    for (const c of COLUMNS[kind]) {
      if (c === "unit" || c === "reference_range" || c === "date") row[c] = text(c);
      if (c === "source_page" && text(c)) row.source_page = Number(text(c));
    }
    mutation.mutate(row);
  };

  if (!open) {
    return (
      <button
        type="button"
        disabled={!!disabledReason}
        title={disabledReason}
        onClick={() => setOpen(true)}
        className="w-full rounded-lg border border-dashed border-slate-300 px-4 py-2 text-sm font-medium text-slate-600 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
      >
        {disabledReason ?? "Add a missed result"}
      </button>
    );
  }

  return (
    <fieldset className="rounded-xl border border-slate-200 bg-white p-4">
      <legend className="px-1 text-sm font-semibold text-slate-700">Add a missed result</legend>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <label className="text-xs font-medium text-slate-600">
          Kind
          <select
            value={kind}
            onChange={(e) => setKind(e.target.value as NewRow["kind"])}
            className={`mt-1 ${INPUT}`}
          >
            <option value="lab">Lab result</option>
            <option value="vital">Vital sign</option>
            {missing.length > 0 && <option value="demographic">Patient detail</option>}
          </select>
        </label>
        {kind === "demographic" && (
          <label className="text-xs font-medium text-slate-600">
            Detail
            <select
              value={demographic || missing[0]}
              onChange={(e) => setDemographic(e.target.value)}
              className={`mt-1 ${INPUT}`}
            >
              {missing.map((k) => (
                <option key={k} value={k}>
                  {DEMOGRAPHICS[k]}
                </option>
              ))}
            </select>
          </label>
        )}
        {COLUMNS[kind].map((c) => (
          <label key={c} className="text-xs font-medium text-slate-600">
            {LABELS[c]}
            {(c === "name" || c === "value") && " *"}
            <input
              value={values[c] ?? ""}
              onChange={(e) => setValues((v) => ({ ...v, [c]: e.target.value }))}
              onKeyDown={(e) => e.key === "Enter" && (e.preventDefault(), submit())}
              type={c === "source_page" ? "number" : "text"}
              min={c === "source_page" ? 1 : undefined}
              max={c === "source_page" ? doc.page_count || undefined : undefined}
              className={`mt-1 ${INPUT}`}
            />
          </label>
        ))}
      </div>
      <div className="mt-3 flex items-center justify-end gap-2">
        {mutation.isError && (
          <p className="mr-auto text-xs text-rose-600">{(mutation.error as Error).message}</p>
        )}
        <button
          type="button"
          onClick={() => setOpen(false)}
          className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50"
        >
          Cancel
        </button>
        <button
          type="button"
          disabled={!ready}
          onClick={submit}
          className="rounded-lg bg-brand-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-brand-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {mutation.isPending ? "Adding…" : "Add result"}
        </button>
      </div>
    </fieldset>
  );
}
