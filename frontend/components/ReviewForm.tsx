"use client";

import { submitCorrections, ValidationError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { DocumentDetail, FieldCorrection, FieldOut } from "@/lib/types";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { AddRowForm } from "./AddRowForm";
import { LabCodes } from "./LabCodes";
import {
  ConfidenceBadge,
  needsReview,
} from "./ConfidenceBadge";

type FormValues = Record<string, string>;

function groupOf(path: string): string {
  if (path.startsWith("demographics")) return "Demographics";
  if (path.startsWith("vitals")) return "Vitals";
  if (path.startsWith("labs")) return "Laboratory Results";
  return "Other";
}

function currentValue(f: FieldOut): string {
  // A corrected field with no value was cleared on purpose: don't bring the machine value back.
  return (f.is_corrected ? f.corrected_value : f.corrected_value ?? f.value) ?? "";
}

function hasValue(f: FieldOut): boolean {
  return !!(f.value && f.value.trim());
}

export function ReviewForm({
  doc,
  onFocusField,
  shownId,
}: {
  doc: DocumentDetail;
  /** Shows where the field came from on the page. */
  onFocusField: (field: FieldOut) => void;
  /** The field whose source is on screen. The keyboard only confirms that one. */
  shownId: string | null;
}) {
  const queryClient = useQueryClient();
  const { hasRole } = useAuth();
  const canWrite = hasRole("admin", "reviewer");
  const fieldRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const [blockerIds, setBlockerIds] = useState<Set<string>>(new Set());
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [confirmedIds, setConfirmedIds] = useState<Set<string>>(new Set());

  const toggleConfirmed = (id: string) =>
    setConfirmedIds((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  const sortedFields = useMemo(
    () =>
      // Rows a reviewer added have no confidence: list them after the ones to check.
      [...doc.fields].sort(
        (a, b) => Number(a.is_manual) - Number(b.is_manual) || a.confidence - b.confidence
      ),
    [doc.fields]
  );

  const defaults = useMemo<FormValues>(() => {
    const v: FormValues = {};
    doc.fields.forEach((f) => {
      v[f.id] = currentValue(f);
    });
    return v;
  }, [doc.fields]);

  const {
    register,
    handleSubmit,
    formState: { isDirty, dirtyFields },
    reset,
  } = useForm<FormValues>({ values: defaults });

  const mutation = useMutation({
    mutationFn: ({
      corrections,
      validate,
    }: {
      corrections: FieldCorrection[];
      validate: boolean;
    }) => submitCorrections(doc.id, corrections, { validate }),
    onSuccess: (updated) => {
      setBlockerIds(new Set());
      setConfirmedIds(new Set());
      queryClient.setQueryData(["document", doc.id], updated);
      queryClient.invalidateQueries({ queryKey: ["audit", doc.id] });
      queryClient.invalidateQueries({ queryKey: ["documents"] });
      reset(
        updated.fields.reduce((acc, f) => {
          acc[f.id] = currentValue(f);
          return acc;
        }, {} as FormValues)
      );
    },
    onError: (err) => {
      if (err instanceof ValidationError) {
        setBlockerIds(new Set(err.blockers.map((b) => b.field_id)));
      }
    },
  });

  const lowConfidenceQueue = useMemo(
    () =>
      sortedFields.filter(
        (f) =>
          (f.review_required || f.correction_required) &&
          !f.is_corrected &&
          !confirmedIds.has(f.id) &&
          hasValue(f)
      ),
    [sortedFields, confirmedIds]
  );

  const reviewCount = sortedFields.filter(
    (f) => f.review_required && hasValue(f)
  ).length;
  const correctionCount = sortedFields.filter(
    (f) =>
      f.correction_required &&
      !f.is_corrected &&
      !confirmedIds.has(f.id) &&
      hasValue(f)
  ).length;

  const grouped = useMemo(() => {
    const map = new Map<string, FieldOut[]>();
    sortedFields.forEach((f) => {
      const g = groupOf(f.json_path);
      if (!map.has(g)) map.set(g, []);
      map.get(g)!.push(f);
    });
    return Array.from(map.entries());
  }, [sortedFields]);

  const buildCorrections = useCallback(
    (values: FormValues): FieldCorrection[] =>
      doc.fields
        .map((f) => ({
          field_id: f.id,
          new_value: values[f.id] === "" ? null : values[f.id],
          confirmed: confirmedIds.has(f.id),
        }))
        .filter((c) => {
          const f = doc.fields.find((x) => x.id === c.field_id)!;
          return c.confirmed || (c.new_value ?? null) !== (f.corrected_value ?? null);
        }),
    [doc.fields, confirmedIds]
  );

  const onSave = (values: FormValues, validate: boolean) => {
    if (validate) {
      const unreviewed = doc.fields.filter(
        (f) =>
          f.correction_required &&
          !f.is_corrected &&
          hasValue(f) &&
          !confirmedIds.has(f.id) &&
          !dirtyFields[f.id]
      );
      if (unreviewed.length > 0) {
        setBlockerIds(new Set(unreviewed.map((f) => f.id)));
        unreviewed[0] &&
          fieldRefs.current[unreviewed[0].id]?.scrollIntoView({
            behavior: "smooth",
            block: "center",
          });
        return;
      }
    }

    // Send only this user's changes: unchanged values may be stale and would
    // overwrite corrections someone else saved in the meantime.
    mutation.mutate({ corrections: buildCorrections(values), validate });
  };

  const goTo = useCallback(
    (field: FieldOut, focusCard = true) => {
      setCurrentId(field.id);
      onFocusField(field);
      if (!focusCard) return;
      const card = fieldRefs.current[field.id];
      card?.scrollIntoView({ behavior: "smooth", block: "center" });
      card?.focus({ preventScroll: true });
    },
    [onFocusField]
  );

  /** The next or previous value still waiting, in the order they are shown. */
  const step = (direction: 1 | -1) => {
    const shown = grouped.flatMap(([, fields]) => fields);
    // Going back also reaches what was just confirmed, so a slip can be undone.
    const waiting = new Set([...lowConfidenceQueue.map((f) => f.id), ...(direction === -1 ? confirmedIds : [])]);
    const at = shown.findIndex((f) => f.id === currentId);
    const ahead = direction === 1 ? [...shown.slice(at + 1), ...shown.slice(0, at + 1)] : [...shown.slice(0, Math.max(at, 0)).reverse(), ...shown.slice(Math.max(at, 0)).reverse()];
    const next = ahead.find((f) => waiting.has(f.id) && f.id !== currentId);
    if (next) goTo(next);
  };

  const canConfirm = (f: FieldOut) =>
    canWrite && (f.review_required || f.correction_required) && !f.is_corrected && !dirtyFields[f.id] && hasValue(f);

  const onKey = (e: KeyboardEvent) => {
    if (e.defaultPrevented || e.repeat || mutation.isPending) return;
    const target = e.target as HTMLElement;
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      // Not while adding a row or choosing a code: those have their own buttons.
      if (canWrite && (!target.closest("input, textarea, select") || target.closest("[data-review-field]"))) {
        e.preventDefault();
        void handleSubmit((v) => onSave(v, true))();
      }
      return;
    }
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const card = target.closest<HTMLElement>("[data-review-field]");
    if (target.closest("input, textarea, select, [contenteditable]")) {
      if (card && (e.key === "Escape" || e.key === "Enter")) {
        e.preventDefault();
        card.focus();
      }
      return;
    }
    const current = doc.fields.find((f) => f.id === currentId);
    const act: Record<string, () => void> = {
      n: () => step(1),
      p: () => step(-1),
      c: () => {
        if (!current || current.id !== shownId || !canConfirm(current)) return;
        toggleConfirmed(current.id);
        if (!confirmedIds.has(current.id)) step(1);
      },
      e: () => current && canWrite && fieldRefs.current[current.id]?.querySelector("input")?.focus(),
      s: () => {
        if (canWrite && (isDirty || confirmedIds.size > 0)) void handleSubmit((v) => onSave(v, false))();
      },
    };
    const run = act[e.key.toLowerCase()];
    if (!run) return;
    e.preventDefault();
    run();
  };
  const latestKey = useRef(onKey);
  latestKey.current = onKey;
  useEffect(() => {
    const listen = (e: KeyboardEvent) => latestKey.current(e);
    window.addEventListener("keydown", listen);
    return () => window.removeEventListener("keydown", listen);
  }, []);

  const warnings = doc.warnings.length > 0 && (
    <ul role="alert" className="space-y-1 rounded-lg border border-rose-300 bg-rose-50 px-4 py-2 text-sm text-rose-800">
      {doc.warnings.map((w) => (
        <li key={w}>{w}</li>
      ))}
    </ul>
  );
  // Adding a row reloads the fields, which would drop edits that aren't saved yet.
  const addRowForm = canWrite && (
    <AddRowForm
      doc={doc}
      disabledReason={
        isDirty || confirmedIds.size > 0 ? "Save your changes before adding a missed result" : undefined
      }
    />
  );

  const labCodes = (
    <LabCodes
      doc={doc}
      canWrite={canWrite}
      disabledReason={isDirty || confirmedIds.size > 0 ? "Save your changes before deciding codes" : undefined}
    />
  );

  if (doc.fields.length === 0) {
    return (
      <div className="space-y-5">
        {warnings}
        <p className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-sm text-slate-500">
          No structured fields were extracted from this document.
        </p>
        {addRowForm}
      </div>
    );
  }

  return (
    <div className="space-y-5">
      {warnings}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-amber-50 px-4 py-2 text-sm text-amber-800">
        <span>
          {reviewCount > 0
            ? `${reviewCount} field(s) need review · ${correctionCount} must be corrected or confirmed before validation`
            : "No value is flagged for review"}
        </span>
        <div className="flex items-center gap-2 text-xs text-amber-700">
          {doc.document_type && (
            <span className="rounded bg-white/60 px-1.5 py-0.5">{doc.document_type}</span>
          )}
          <span>
            {doc.extraction_method} · {doc.prompt_version ?? "—"}
          </span>
        </div>
      </div>

      {canWrite && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-4 py-2 text-xs text-slate-600">
          <button
            type="button"
            onClick={() => step(1)}
            disabled={lowConfidenceQueue.length === 0}
            className="font-medium text-rose-700 hover:underline disabled:text-slate-400 disabled:no-underline"
          >
            {lowConfidenceQueue.length > 0 ? `Next to check (${lowConfidenceQueue.length} left)` : "Nothing left to check"}
          </button>
          <span className="flex flex-wrap gap-x-3 gap-y-1">
            {[["N", "next"], ["P", "previous"], ["C", "confirm"], ["E", "edit"], ["Esc", "stop editing"], ["S", "save draft"], ["Ctrl/⌘ Enter", "save and validate"]].map(([key, does]) => (
              <span key={key} className="whitespace-nowrap">
                <kbd className="rounded border border-slate-300 bg-slate-50 px-1 font-mono text-[10px]">{key}</kbd> {does}
              </span>
            ))}
          </span>
        </div>
      )}

      {addRowForm}

      {labCodes}

      <form className="space-y-5">
        {grouped.map(([group, fields]) => (
          <fieldset
            key={group}
            className="rounded-xl border border-slate-200 bg-white p-4"
          >
            <legend className="px-1 text-sm font-semibold text-slate-700">
              {group}
              <span className="ml-2 text-xs font-normal text-slate-400">
                sorted by confidence ↑
              </span>
            </legend>
            <div className="mt-2 space-y-3">
              {fields.map((f) => {
                const flagged = !f.is_manual && needsReview(f.confidence, hasValue(f));
                const mustCorrect =
                  f.correction_required &&
                  !f.is_corrected &&
                  !confirmedIds.has(f.id) &&
                  hasValue(f);
                const blocked = blockerIds.has(f.id) && !confirmedIds.has(f.id);
                return (
                  <div
                    key={f.id}
                    ref={(el) => {
                      fieldRefs.current[f.id] = el;
                    }}
                    data-review-field={f.json_path}
                    tabIndex={-1}
                    onFocus={(e) => {
                      // Clicking or tabbing into a value shows its source too.
                      if (e.target !== e.currentTarget && f.id !== currentId) goTo(f, false);
                    }}
                    className={`rounded-lg border p-3 focus:outline-none ${
                      f.id === currentId ? "shadow-md ring-2 ring-brand-500 " : ""
                    }${
                      blocked || mustCorrect
                        ? "border-rose-400 bg-rose-50/60"
                        : flagged
                          ? "border-amber-200 bg-amber-50/40"
                          : "border-slate-100"
                    }`}
                  >
                    <div className="mb-1 flex items-center justify-between gap-2">
                      <label className="text-xs font-medium text-slate-600">
                        {f.label}
                        {f.is_corrected && !f.is_manual && (
                          <span className="ml-2 rounded bg-brand-50 px-1.5 py-0.5 text-[10px] font-semibold text-brand-700">
                            corrected
                          </span>
                        )}
                        {f.is_manual && (
                          <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600">
                            added by reviewer
                          </span>
                        )}
                        {mustCorrect && (
                          <span className="ml-2 rounded bg-rose-100 px-1.5 py-0.5 text-[10px] font-semibold text-rose-700">
                            correct or confirm
                          </span>
                        )}
                      </label>
                      <div className="flex items-center gap-2">
                        {canConfirm(f) && (
                          <button
                            type="button"
                            aria-pressed={confirmedIds.has(f.id)}
                            disabled={mutation.isPending}
                            onClick={() => toggleConfirmed(f.id)}
                            className="text-[11px] font-medium text-brand-600 hover:underline"
                            title="The extracted value matches the source document"
                          >
                            {confirmedIds.has(f.id) ? "Confirmed ✓ (undo)" : "Confirm as correct"}
                          </button>
                        )}
                        {!f.is_manual && <ConfidenceBadge confidence={f.confidence} />}
                        {f.source_page && (
                          <button
                            type="button"
                            onClick={() => goTo(f)}
                            className="text-[11px] font-medium text-brand-600 hover:underline"
                            title="Show where this came from"
                          >
                            p.{f.source_page}
                          </button>
                        )}
                      </div>
                    </div>
                    <input
                      {...register(f.id)}
                      placeholder="—"
                      disabled={!canWrite || mutation.isPending}
                      className="w-full rounded-md border border-slate-200 px-2.5 py-1.5 text-sm text-slate-900 focus:border-brand-500 focus:outline-none focus:ring-1 focus:ring-brand-500 disabled:bg-slate-50 disabled:text-slate-500"
                    />
                    {f.source_text && (
                      <p className="mt-1.5 rounded bg-slate-50 px-2 py-1 font-mono text-[11px] text-slate-600">
                        source: &ldquo;{f.source_text}&rdquo;
                      </p>
                    )}
                    {f.issues.length > 0 && (
                      <p className={`mt-1 text-[11px] font-medium ${mustCorrect ? "text-rose-600" : "text-amber-700"}`}>
                        {f.issues.join(". ")}
                      </p>
                    )}
                    {f.decision.skips_review && f.decision.reads_agree && (
                      <p className="mt-1 text-[11px] text-slate-500">
                        Read from a scan: two readings agree ({f.decision.ocr_confidence}% sure) and the decimals match the range
                      </p>
                    )}
                    {f.is_corrected && !f.is_manual && f.value !== currentValue(f) && (
                      <p className="mt-1 text-[11px] text-slate-400">
                        machine value: {f.value ?? "∅"}
                      </p>
                    )}
                    {blocked && (
                      <p className="mt-1 text-[11px] font-medium text-rose-600">
                        Correct or confirm this field before validating
                      </p>
                    )}
                  </div>
                );
              })}
            </div>
          </fieldset>
        ))}

        <div className="sticky bottom-0 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white/90 px-4 py-3 backdrop-blur">
          <span className="text-xs text-slate-500">
            {["validated", "approved", "exported"].includes(doc.status)
              ? "Signed off. Changing a value reopens the document, and it must be validated again."
              : correctionCount > 0
                ? `${correctionCount} field(s) must be corrected or confirmed before validation.`
                : "Review extracted values, then validate."}
          </span>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={!canWrite || (!isDirty && confirmedIds.size === 0) || mutation.isPending}
              onClick={handleSubmit((v) => onSave(v, false))}
              className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Save draft
            </button>
            <button
              type="button"
              disabled={!canWrite || mutation.isPending}
              onClick={handleSubmit((v) => onSave(v, true))}
              className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white transition hover:bg-brand-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {mutation.isPending ? "Saving…" : "Save & Validate"}
            </button>
          </div>
        </div>

        {mutation.isError && !(mutation.error instanceof ValidationError) && (
          <p className="text-sm text-rose-600">
            Save failed: {(mutation.error as Error).message}
          </p>
        )}
        {mutation.error instanceof ValidationError && (
          <p className="text-sm text-rose-600">
            {mutation.error.message} — press N to go through what is left.
          </p>
        )}
      </form>
    </div>
  );
}
