"use client";

import { getAccuracy, getReviewerEfficiency } from "@/lib/api";
import type { AccuracyBucket } from "@/lib/types";
import { useQuery } from "@tanstack/react-query";

function pct(n: number): string {
  return `${(n * 100).toFixed(1)}%`;
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4">
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
        {label}
      </p>
      <p className="mt-1 text-2xl font-semibold text-slate-900">{value}</p>
    </div>
  );
}

function AccuracyTable({ buckets }: { buckets: AccuracyBucket[] }) {
  return (
    <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
          <tr>
            <th className="px-4 py-3">Document Type</th>
            <th className="px-4 py-3">Fields</th>
            <th className="px-4 py-3">Exact Match</th>
            <th className="px-4 py-3">Missing</th>
            <th className="px-4 py-3">Incorrect</th>
            <th className="px-4 py-3">Severity (n/min/maj)</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {buckets.map((b) => (
            <tr key={b.document_type}>
              <td className="px-4 py-3 font-medium text-slate-800">
                {b.document_type}
              </td>
              <td className="px-4 py-3 text-slate-600">{b.total_fields}</td>
              <td className="px-4 py-3 text-emerald-700">
                {pct(b.exact_match_accuracy)}
              </td>
              <td className="px-4 py-3 text-amber-700">{pct(b.missing_rate)}</td>
              <td className="px-4 py-3 text-rose-700">
                {pct(b.incorrect_rate)}
              </td>
              <td className="px-4 py-3 text-slate-600">
                {b.severity.none} / {b.severity.minor} / {b.severity.major}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function MetricsPage() {
  const accuracy = useQuery({ queryKey: ["accuracy"], queryFn: getAccuracy });
  const efficiency = useQuery({
    queryKey: ["reviewer-efficiency"],
    queryFn: getReviewerEfficiency,
  });

  return (
    <div className="space-y-8">
      <section>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
          Accuracy & ROI Metrics
        </h1>
        <p className="mt-1 text-sm text-slate-500">
          Field-level accuracy and reviewer efficiency across reviewed documents.
        </p>
      </section>

      {accuracy.data && (
        <section className="space-y-4">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
            Field Accuracy ({accuracy.data.documents_considered} documents)
          </h2>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat
              label="Exact Match"
              value={pct(accuracy.data.overall.exact_match_accuracy)}
            />
            <Stat
              label="Missing Rate"
              value={pct(accuracy.data.overall.missing_rate)}
            />
            <Stat
              label="Incorrect Rate"
              value={pct(accuracy.data.overall.incorrect_rate)}
            />
            <Stat
              label="Total Fields"
              value={`${accuracy.data.overall.total_fields}`}
            />
          </div>
          {accuracy.data.by_document_type.length > 0 && (
            <AccuracyTable buckets={accuracy.data.by_document_type} />
          )}
        </section>
      )}

      {efficiency.data && (
        <section className="space-y-4">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
            Reviewer Efficiency
          </h2>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            <Stat
              label="Docs Validated"
              value={`${efficiency.data.documents_validated}`}
            />
            <Stat
              label="Avg Review Time"
              value={`${(efficiency.data.avg_review_seconds / 60).toFixed(1)} min`}
            />
            <Stat
              label="Avg Processing"
              value={`${(efficiency.data.avg_processing_ms / 1000).toFixed(1)} s`}
            />
          </div>
          {efficiency.data.reviewers.length > 0 && (
            <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                  <tr>
                    <th className="px-4 py-3">Reviewer</th>
                    <th className="px-4 py-3">Documents</th>
                    <th className="px-4 py-3">Avg / Doc</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {efficiency.data.reviewers.map((r) => (
                    <tr key={r.reviewer}>
                      <td className="px-4 py-3 font-medium text-slate-800">
                        {r.reviewer}
                      </td>
                      <td className="px-4 py-3 text-slate-600">{r.documents}</td>
                      <td className="px-4 py-3 text-slate-600">
                        {(r.avg_seconds_per_doc / 60).toFixed(1)} min
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {(accuracy.isError || efficiency.isError) && (
        <p className="text-sm text-rose-600">Failed to load metrics.</p>
      )}
    </div>
  );
}
