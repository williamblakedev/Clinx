import { CORRECTION_THRESHOLD, REVIEW_THRESHOLD } from "@/lib/types";

function tier(confidence: number): {
  label: string;
  className: string;
} {
  if (confidence >= 0.85) {
    return { label: "High", className: "text-ink-2" };
  }
  if (confidence >= REVIEW_THRESHOLD) {
    return { label: "Medium", className: "text-ink" };
  }
  if (confidence > 0) {
    return { label: "Low", className: "text-signal" };
  }
  return { label: "None", className: "text-ink-3" };
}

export function ConfidenceBadge({ confidence }: { confidence: number }) {
  const t = tier(confidence);
  const pct = Math.round(confidence * 100);
  return (
    <span
      className={`inline-flex items-center gap-1 whitespace-nowrap text-xs font-medium tabular-nums ${t.className}`}
      title={`Model confidence: ${pct}%`}
    >
      {t.label}
      <span className="font-normal">{pct}%</span>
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
