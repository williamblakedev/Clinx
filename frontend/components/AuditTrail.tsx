"use client";

import { getAuditTrail } from "@/lib/api";
import type { AuditEntry } from "@/lib/types";
import { useQuery } from "@tanstack/react-query";

const LABELS: Record<string, string> = {
  "document.uploaded": "Document uploaded",
  "processing.started": "Processing started",
  "processing.reprocess": "Reprocessing started",
  "reprocess.requested": "Reprocess requested",
  "text.extracted": "Text extracted",
  "extraction.completed": "Clinical extraction completed",
  "field.corrected": "Field corrected",
  "fields.saved": "Draft corrections saved",
  "row.added": "Missed result added",
  "code.proposed": "Lab code suggested by an AI assistant",
  "document.validated": "Document validated",
  "processing.failed": "Processing failed",
};

function summarise(entry: AuditEntry): string {
  const p = entry.payload || {};
  switch (entry.event_type) {
    case "text.extracted":
      return `${p.page_count ?? "?"} page(s) via ${p.method ?? "text"}, ${p.chars ?? 0} chars`;
    case "extraction.completed":
      return `${p.field_count ?? 0} fields, ${p.low_confidence_fields ?? p.review_required_fields ?? 0} review, few-shot ${p.few_shot_count ?? 0}, chunks ${p.chunk_count ?? 1} (${p.model ?? ""})`;
    case "field.corrected":
      return `${p.json_path}: "${p.old_value ?? "∅"}" → "${p.new_value ?? "∅"}"`;
    case "document.validated":
      return `${p.corrections_applied ?? 0} correction(s) applied`;
    case "processing.failed":
      return String(p.error ?? "");
    default:
      return "";
  }
}

export function AuditTrail({ documentId }: { documentId: string }) {
  const { data, isLoading } = useQuery({
    queryKey: ["audit", documentId],
    queryFn: () => getAuditTrail(documentId),
  });

  if (isLoading) {
    return <p className="text-sm text-slate-500">Loading audit trail…</p>;
  }
  if (!data || data.length === 0) {
    return <p className="text-sm text-slate-500">No audit events yet.</p>;
  }

  return (
    <ol className="relative space-y-4 border-l border-slate-200 pl-5">
      {data.map((entry) => (
        <li key={entry.id} className="relative">
          <span className="absolute -left-[1.42rem] top-1 h-2.5 w-2.5 rounded-full bg-brand-500 ring-4 ring-white" />
          <div className="flex items-baseline justify-between gap-2">
            <p className="text-sm font-medium text-slate-800">
              {LABELS[entry.event_type] ?? entry.event_type}
            </p>
            <time className="shrink-0 text-xs text-slate-400">
              {new Date(entry.created_at).toLocaleString()}
            </time>
          </div>
          {summarise(entry) && (
            <p className="mt-0.5 break-words text-xs text-slate-500">
              {summarise(entry)}
            </p>
          )}
          <p className="mt-0.5 text-[11px] uppercase tracking-wide text-slate-400">
            {entry.actor}
          </p>
        </li>
      ))}
    </ol>
  );
}
