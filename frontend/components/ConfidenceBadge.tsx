import { CORRECTION_THRESHOLD, REVIEW_THRESHOLD } from "@/lib/types";

function tier(confidence: number): {
  label: string;
  className: string;
} {
  if (confidence >= 0.85) {
    return { label: "High", className: "bg-emerald-100 text-emerald-700" };
  }
  if (confidence >= REVIEW_THRESHOLD) {
    return { label: "Medium", className: "bg-amber-100 text-amber-700" };
  }
  if (confidence > 0) {
    return { label: "Low", className: "bg-rose-100 text-rose-700" };
  }
  return { label: "None", className: "bg-slate-100 text-slate-500" };
}

export function ConfidenceBadge({ confidence }: { confidence: number }) {
  const t = tier(confidence);
  const pct = Math.round(confidence * 100);
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ${t.className}`}
      title={`Model confidence: ${pct}%`}
    >
      {t.label}
      <span className="opacity-70">{pct}%</span>
    </span>
  );
}

/** confidence < 0.7 with a value → flagged for review */
export function needsReview(confidence: number, hasValue = true): boolean {
  return hasValue && confidence < REVIEW_THRESHOLD;
}

/** confidence < 0.4 with a value → must be corrected before validation */
export function requiresCorrection(confidence: number, hasValue = true): boolean {
  return hasValue && confidence < CORRECTION_THRESHOLD;
}
