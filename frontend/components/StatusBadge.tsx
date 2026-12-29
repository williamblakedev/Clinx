import type { DocumentStatus } from "@/lib/types";

const MAP: Record<string, { label: string; className: string; pulse?: boolean }> = {
  uploaded: { label: "Uploaded", className: "text-ink-2" },
  processing: { label: "Processing", className: "text-ink-2", pulse: true },
  extracting_text: { label: "Extracting text", className: "text-ink-2", pulse: true },
  extracting_structured: {
    label: "Extracting data",
    className: "text-ink-2",
    pulse: true,
  },
  completed: { label: "Needs Review", className: "text-signal" },
  extracted: { label: "Needs Review", className: "text-signal" },
  ready_for_review: { label: "Ready for Review", className: "text-signal" },
  in_review: { label: "In Review", className: "text-signal" },
  validated: { label: "Validated", className: "text-ok" },
  approved: { label: "Approved", className: "text-ok" },
  exported: { label: "Exported", className: "text-ok" },
  failed: { label: "Failed", className: "text-stop" },
};

export function StatusBadge({ status }: { status: DocumentStatus }) {
  const m = MAP[status] ?? MAP.uploaded;
  return (
    <span
      className={`label inline-flex items-center ${m.className}`}
    >
      {m.pulse && (
        <span className="mr-1 h-1.5 w-1.5 animate-pulse rounded-sm bg-current" />
      )}
      {m.label}
    </span>
  );
}
