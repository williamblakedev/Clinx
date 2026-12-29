"use client";

import { listDocuments } from "@/lib/api";
import { isProcessing, isReviewable, type DocumentSummary } from "@/lib/types";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { StatusBadge } from "./StatusBadge";

function hasActiveProcessing(docs: DocumentSummary[] | undefined): boolean {
  return !!docs?.some((d) => isProcessing(d.status));
}

export function DocumentList() {
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["documents"],
    queryFn: listDocuments,
    refetchInterval: (q) => (hasActiveProcessing(q.state.data) ? 2000 : false),
  });

  if (isLoading) {
    return <p className="text-sm text-slate-500">Loading documents…</p>;
  }
  if (isError) {
    return (
      <p className="text-sm text-rose-600">
        Could not load documents: {(error as Error).message}
      </p>
    );
  }
  if (!data || data.length === 0) {
    return (
      <p className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-center text-sm text-slate-500">
        No documents yet. Upload a clinical PDF to begin.
      </p>
    );
  }

  return (
    <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
      <table className="min-w-full divide-y divide-slate-200 text-sm">
        <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
          <tr>
            <th className="px-4 py-3">Document</th>
            <th className="px-4 py-3">Status</th>
            <th className="px-4 py-3">Pages</th>
            <th className="px-4 py-3">Uploaded</th>
            <th className="px-4 py-3" />
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {data.map((doc) => (
            <tr key={doc.id} className="hover:bg-slate-50">
              <td className="px-4 py-3 font-medium text-slate-800">
                {doc.filename}
              </td>
              <td className="px-4 py-3">
                <StatusBadge status={doc.status} />
              </td>
              <td className="px-4 py-3 text-slate-600">
                {doc.page_count || "—"}
              </td>
              <td className="px-4 py-3 text-slate-500">
                {new Date(doc.created_at).toLocaleString()}
              </td>
              <td className="px-4 py-3 text-right">
                {isReviewable(doc.status) ? (
                  <Link
                    href={`/documents/${doc.id}`}
                    className="font-medium text-brand-600 hover:text-brand-700"
                  >
                    Review →
                  </Link>
                ) : doc.status === "failed" ? (
                  <span className="text-xs text-rose-600">{doc.error}</span>
                ) : (
                  <span className="text-xs text-slate-400">Processing…</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
