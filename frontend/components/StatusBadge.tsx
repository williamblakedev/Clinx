import type { DocumentStatus } from "@/lib/types";

const MAP: Record<string, { label: string; className: string; pulse?: boolean }> = {
  uploaded: { label: "Uploaded", className: "bg-slate-100 text-slate-600" },
  processing: { label: "Processing", className: "bg-blue-100 text-blue-700", pulse: true },
  extracting_text: { label: "Extracting text", className: "bg-blue-100 text-blue-700", pulse: true },
  extracting_structured: {
    label: "Extracting data",
    className: "bg-indigo-100 text-indigo-700",
    pulse: true,
  },
  completed: { label: "Needs Review", className: "bg-amber-100 text-amber-700" },
  extracted: { label: "Needs Review", className: "bg-amber-100 text-amber-700" },
  ready_for_review: { label: "Ready for Review", className: "bg-amber-100 text-amber-700" },
  in_review: { label: "In Review", className: "bg-orange-100 text-orange-700" },
  validated: { label: "Validated", className: "bg-emerald-100 text-emerald-700" },
  approved: { label: "Approved", className: "bg-teal-100 text-teal-700" },
  exported: { label: "Exported", className: "bg-violet-100 text-violet-700" },
  failed: { label: "Failed", className: "bg-rose-100 text-rose-700" },
};

export function StatusBadge({ status }: { status: DocumentStatus }) {
  const m = MAP[status] ?? MAP.uploaded;
  return (
    <span
      className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${m.className}`}
    >
      {m.pulse && (
        <span className="mr-1 h-1.5 w-1.5 animate-pulse rounded-full bg-current" />
      )}
      {m.label}
    </span>
  );
}
