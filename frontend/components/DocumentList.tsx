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
    return <p className="text-sm text-ink-2">Loading documents…</p>;
  }
  if (isError) {
    return (
      <p className="text-sm text-stop">
        Could not load documents: {(error as Error).message}
      </p>
    );
  }
  if (!data || data.length === 0) {
    return (
      <p className="border-t border-rule pt-6 text-ink-2">
        No documents yet.
      </p>
    );
  }

  return (
    <table className="rows">
      <thead>
        <tr>
          <th>Document</th>
          <th>Status</th>
          <th className="hidden sm:table-cell">Pages</th>
          <th className="hidden sm:table-cell">Uploaded</th>
          <th>
            <span className="sr-only">Action</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {data.map((doc) => (
          <tr key={doc.id}>
            <td className="break-all font-medium">{doc.filename}</td>
            <td>
              <StatusBadge status={doc.status} />
            </td>
            <td className="hidden text-ink-2 sm:table-cell">{doc.page_count || "–"}</td>
            <td className="hidden text-ink-2 sm:table-cell">{new Date(doc.created_at).toLocaleString()}</td>
            <td className="text-right">
              {isReviewable(doc.status) ? (
                <Link href={`/documents/${doc.id}`} className="link">
                  Review<span className="sr-only"> {doc.filename}</span>
                </Link>
              ) : doc.status === "failed" ? (
                <span className="text-sm text-stop">{doc.error}</span>
              ) : (
                <span className="text-sm text-ink-3">Processing…</span>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
