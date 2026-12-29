"use client";

import { getAccuracy, getReviewerEfficiency } from "@/lib/api";
import type { AccuracyBucket } from "@/lib/types";
import { useQuery } from "@tanstack/react-query";

function pct(n: number): string {
  return `${(n * 100).toFixed(1)}%`;
}

function Figures({ items }: { items: [string, string][] }) {
  return (
    <dl className="mt-5 flex flex-wrap gap-x-14 gap-y-6">
      {items.map(([label, value]) => (
        <div key={label} className="flex flex-col-reverse">
          <dt className="mt-1 text-sm text-ink-2">{label}</dt>
          <dd className="heading text-4xl tabular-nums">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function AccuracyTable({ buckets }: { buckets: AccuracyBucket[] }) {
  return (
    <>
    <p className="mt-8 text-sm text-ink-3 sm:hidden">Scroll the table sideways for more columns.</p>
    <div role="region" aria-label="Accuracy by document type" tabIndex={0} className="relative mt-3 overflow-x-auto sm:mt-8">
      <table className="rows min-w-[40rem]">
        <thead>
          <tr>
            <th>Document type</th>
            <th>Values</th>
            <th>Right</th>
            <th>Missing</th>
            <th>Wrong</th>
            <th>Minor errors</th>
            <th>Major errors</th>
          </tr>
        </thead>
        <tbody>
          {buckets.map((b) => (
            <tr key={b.document_type}>
              <td className="font-medium">{(b.document_type ?? "unknown").replace(/_/g, " ")}</td>
              <td>{b.total_fields}</td>
              <td>{pct(b.exact_match_accuracy)}</td>
              <td>{pct(b.missing_rate)}</td>
              <td>{pct(b.incorrect_rate)}</td>
              <td>{b.severity.minor}</td>
              <td>{b.severity.major}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    </>
  );
}

export default function MetricsPage() {
  const accuracy = useQuery({ queryKey: ["accuracy"], queryFn: getAccuracy });
  const efficiency = useQuery({
    queryKey: ["reviewer-efficiency"],
    queryFn: getReviewerEfficiency,
  });

  return (
    <div>
      <h1 className="display text-[clamp(2.2rem,1.4rem+3vw,4rem)]">Metrics</h1>
      <p className="prose-body mt-5 max-w-[38rem]">How often the extracted values were right, going by what reviewers changed, and how long reviews took.</p>

      {accuracy.data?.documents_considered === 0 && (
        <p className="mt-14 border-t border-rule pt-6 text-ink-2">No reviewed documents yet, so there is no accuracy to show.</p>
      )}

      {accuracy.data && accuracy.data.documents_considered > 0 && (
        <section className="mt-14">
          <h2 className="heading text-2xl">
            Accuracy over {accuracy.data.documents_considered} reviewed {accuracy.data.documents_considered === 1 ? "document" : "documents"}
          </h2>
          <Figures
            items={[
              ["values right", pct(accuracy.data.overall.exact_match_accuracy)],
              ["missing", pct(accuracy.data.overall.missing_rate)],
              ["wrong", pct(accuracy.data.overall.incorrect_rate)],
              ["values in all", accuracy.data.overall.total_fields.toLocaleString()],
            ]}
          />
          {accuracy.data.by_document_type.length > 0 && <AccuracyTable buckets={accuracy.data.by_document_type} />}
        </section>
      )}

      {efficiency.data && (
        <section className="mt-16">
          <h2 className="heading text-2xl">Review time</h2>
          <Figures
            items={[
              ["documents validated", `${efficiency.data.documents_validated}`],
              ["average review", `${(efficiency.data.avg_review_seconds / 60).toFixed(1)} min`],
              ["average processing", `${(efficiency.data.avg_processing_ms / 1000).toFixed(1)} s`],
            ]}
          />
          {efficiency.data.reviewers.length > 0 && (
            <table className="rows mt-8">
              <thead>
                <tr>
                  <th>Reviewer</th>
                  <th>Documents</th>
                  <th>Average each</th>
                </tr>
              </thead>
              <tbody>
                {efficiency.data.reviewers.map((r) => (
                  <tr key={r.reviewer}>
                    <td className="break-all font-medium">{r.reviewer}</td>
                    <td>{r.documents}</td>
                    <td>{(r.avg_seconds_per_doc / 60).toFixed(1)} min</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {(accuracy.isError || efficiency.isError) && (
        <p role="alert" className="mt-8 text-sm text-stop">
          Failed to load metrics.
        </p>
      )}
    </div>
  );
}
