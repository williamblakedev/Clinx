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

const COLUMN: Record<string, string> = {
  test_name: "test name",
  reference_range: "reference range",
};

/** "Urea · value" says more than "Lab 10 - Value". Falls back to the label when a row has no name. */
function titleOf(f: FieldOut, fields: FieldOut[]): string {
  const [, row, column] = /^((?:labs|vitals)\[\d+\])\.(\w+)$/.exec(f.json_path) ?? [];
  if (!row) return f.label;
  const name = fields.find((x) => x.json_path === `${row}.test_name` || x.json_path === `${row}.name`);
  const text = name && currentValue(name).trim();
  return text ? `${text} · ${COLUMN[column] ?? column.replace(/_/g, " ")}` : f.label;
}

/** The machine read a value, or says that one is missing. */
function canCheck(f: FieldOut): boolean {
  return !!f.value?.trim() || (!f.is_manual && f.issues.length > 0);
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
    watch,
  } = useForm<FormValues>({ values: defaults });

  // A value the machine never read is settled by typing one. Emptied again, it goes back to waiting.
  const unread = doc.fields.filter((f) => !f.value && canCheck(f)).map((f) => f.id);
  const typed = watch(unread);
  const emptyIds = unread.filter((_, i) => !typed[i]?.trim()).join();
  const isEmpty = useCallback((f: FieldOut) => emptyIds.split(",").includes(f.id), [emptyIds]);
  const isSettled = useCallback((f: FieldOut) => f.is_corrected && !isEmpty(f), [isEmpty]);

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
          !isSettled(f) &&
          !confirmedIds.has(f.id) &&
          canCheck(f)
      ),
    [sortedFields, confirmedIds, isSettled]
  );

  const reviewCount = sortedFields.filter(
    (f) => f.review_required && canCheck(f)
  ).length;
  const correctionCount = sortedFields.filter(
    (f) =>
      f.correction_required &&
      !isSettled(f) &&
      !confirmedIds.has(f.id) &&
      canCheck(f)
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
          !isSettled(f) &&
          canCheck(f) &&
          !confirmedIds.has(f.id) &&
          (!dirtyFields[f.id] || isEmpty(f))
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
    canWrite && (f.review_required || f.correction_required) && !isSettled(f) && (!dirtyFields[f.id] || isEmpty(f)) && canCheck(f);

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
    <ul role="alert" className="space-y-1 rounded-sm border border-stop/50 bg-stop/10 px-4 py-2 text-sm text-stop">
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
        <p className="rounded-sm border border-rule bg-raise px-4 py-6 text-sm text-ink-2">
          No structured fields were extracted from this document.
        </p>
        {addRowForm}
      </div>
    );
  }

  return (
    <div className="space-y-5">
      {warnings}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <h2 className="heading text-xl sm:text-2xl">
            {reviewCount > 0 ? `${reviewCount} ${reviewCount === 1 ? "value" : "values"} to check` : "No values to check"}
          </h2>
          {canWrite && (
            <button
              type="button"
              onClick={() => step(1)}
              disabled={lowConfidenceQueue.length === 0}
              className="btn"
            >
              {lowConfidenceQueue.length > 0 ? (
                <span>
                  Next<span className="max-sm:sr-only"> to check</span> ({lowConfidenceQueue.length} left)
                </span>
              ) : (
                "Nothing left to check"
              )}
            </button>
          )}
        </div>
        {canWrite && (
          <p className="hidden flex-wrap gap-x-3 gap-y-1 text-xs text-ink-2 lg:flex">
            {[["N", "next"], ["P", "previous"], ["C", "confirm"], ["E", "edit"], ["Esc", "stop editing"], ["S", "save draft"], ["Ctrl/⌘ Enter", "save and validate"]].map(([key, does]) => (
              <span key={key} className="whitespace-nowrap">
                <kbd className="rounded-sm border border-rule-strong px-1 font-mono text-xs">{key}</kbd> {does}
              </span>
            ))}
          </p>
        )}
      </div>

      <form className="space-y-8">
        {grouped.map(([group, fields]) => (
          <fieldset
            key={group}
            className="min-w-0"
          >
            <legend className="heading text-lg">
              {group}
              <span className="ml-3 font-sans text-sm font-normal tracking-normal text-ink-3">
                least certain first
              </span>
            </legend>
            <div className="mt-3 border-b border-rule">
              {fields.map((f) => {
                const flagged = !f.is_manual && needsReview(f.confidence, canCheck(f));
                const mustCorrect =
                  f.correction_required &&
                  !isSettled(f) &&
                  !confirmedIds.has(f.id) &&
                  canCheck(f);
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
                    className={`relative border-t border-rule px-3 py-2.5 focus:outline-none ${
                      f.id === currentId ? "z-[1] shadow-[inset_0_0_0_2px_#ece6da] " : ""
                    }${blocked || mustCorrect ? "bg-stop/10" : flagged ? "bg-signal/[0.08]" : ""}`}
                  >
                    <div className="mb-1.5 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                      <label htmlFor={`value-${f.id}`} className="text-[13px] font-medium text-ink">
                        {titleOf(f, doc.fields)}
                        {isSettled(f) && !f.is_manual && (
                          <span className="ml-2 text-ok">
                            corrected
                          </span>
                        )}
                        {f.is_manual && (
                          <span className="ml-2 text-ink-2">
                            added by reviewer
                          </span>
                        )}
                        {mustCorrect && (
                          <span className="ml-2 text-stop">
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
                            className="link text-[13px]"
                            title={f.value ? "The extracted value matches the source document" : "The source document shows no value for this test"}
                          >
                            {confirmedIds.has(f.id) ? "Confirmed ✓ (undo)" : f.value ? "Confirm as correct" : "Confirm there is none"}
                          </button>
                        )}
                        {!f.is_manual && f.value && <ConfidenceBadge confidence={f.confidence} />}
                        {f.source_page && (
                          <button
                            type="button"
                            onClick={() => goTo(f)}
                            className="link text-[13px]"
                            title="Show where this came from"
                          >
                            p.{f.source_page}
                          </button>
                        )}
                      </div>
                    </div>
                    <input
                      {...register(f.id)}
                      id={`value-${f.id}`}
                      placeholder="—"
                      disabled={!canWrite || mutation.isPending}
                      className="input"
                    />
                    {f.source_text && (
                      <p title={f.source_text} className="mt-1.5 truncate font-mono text-xs text-ink-3">
                        &ldquo;{f.source_text}&rdquo;
                      </p>
                    )}
                    {f.issues.length > 0 && (
                      <p className={`mt-1 text-xs font-medium ${mustCorrect ? "text-stop" : "text-signal-hot"}`}>
                        {f.issues.join(". ")}
                      </p>
                    )}
                    {f.decision.skips_review && f.decision.reads_agree && (
                      <p className="mt-1 text-xs text-ink-2">
                        Read from a scan: two readings agree ({f.decision.ocr_confidence}% sure) and the decimals match the range
                      </p>
                    )}
                    {f.is_corrected && !f.is_manual && f.value !== currentValue(f) && (
                      <p className="mt-1 text-xs text-ink-3">
                        machine value: {f.value ?? "∅"}
                      </p>
                    )}
                    {blocked && (
                      <p className="mt-1 text-xs font-medium text-stop">
                        Correct or confirm this field before validating
                      </p>
                    )}
                  </div>
                );
              })}
            </div>
          </fieldset>
        ))}

        <div className="sticky bottom-0 z-[2] flex items-center justify-between gap-3 border-t border-rule-strong bg-bg py-3">
          <span className="text-xs text-ink-2">
            {["validated", "approved", "exported"].includes(doc.status)
              ? "Signed off. Changing a value reopens the document, and it must be validated again."
              : correctionCount > 0
                ? `${correctionCount} must be corrected or confirmed first.`
                : "Check the values, then validate."}
          </span>
          <div className="flex shrink-0 gap-2 whitespace-nowrap">
            <button
              type="button"
              disabled={!canWrite || (!isDirty && confirmedIds.size === 0) || mutation.isPending}
              onClick={handleSubmit((v) => onSave(v, false))}
              className="btn-quiet"
            >
              Save draft
            </button>
            <button
              type="button"
              disabled={!canWrite || mutation.isPending}
              onClick={handleSubmit((v) => onSave(v, true))}
              className="btn"
            >
              {mutation.isPending ? "Saving…" : "Save & Validate"}
            </button>
          </div>
        </div>

        {mutation.isError && !(mutation.error instanceof ValidationError) && (
          <p className="text-sm text-stop">
            Save failed: {(mutation.error as Error).message}
          </p>
        )}
        {mutation.error instanceof ValidationError && (
          <p className="text-sm text-stop">
            {mutation.error.message} — press N to go through what is left.
          </p>
        )}
      </form>

      {addRowForm}

      {labCodes}
    </div>
  );
}
