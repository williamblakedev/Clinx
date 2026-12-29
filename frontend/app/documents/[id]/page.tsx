"use client";

import { AuditTrail } from "@/components/AuditTrail";
import { PageView } from "@/components/PageView";
import { ReviewForm } from "@/components/ReviewForm";
import { StatusBadge } from "@/components/StatusBadge";
import { WorkflowPanel } from "@/components/WorkflowPanel";
import { getDocument, reprocessDocument } from "@/lib/api";
import type { FieldOut } from "@/lib/types";
import { isProcessing } from "@/lib/types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useState } from "react";

export default function DocumentReviewPage() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const queryClient = useQueryClient();
  const [focusPage, setFocusPage] = useState(1);
  const [highlightField, setHighlightField] = useState<FieldOut | null>(null);

  const [shownId, setShownId] = useState<string | null>(null);
  const showSource = useCallback((field: FieldOut) => {
    setHighlightField(field);
    const page = field.boxes[0]?.page ?? field.source_page;
    if (page) setFocusPage(page);
  }, []);

  const { data: doc, isLoading, isError, error } = useQuery({
    queryKey: ["document", id],
    queryFn: () => getDocument(id),
    refetchInterval: (q) =>
      q.state.data && isProcessing(q.state.data.status) ? 2000 : false,
  });

  const reprocess = useMutation({
    mutationFn: () => reprocessDocument(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["document", id] });
      queryClient.invalidateQueries({ queryKey: ["documents"] });
      queryClient.invalidateQueries({ queryKey: ["audit", id] });
    },
  });

  if (isLoading) {
    return <p className="text-sm text-slate-500">Loading document…</p>;
  }
  if (isError || !doc) {
    return (
      <p className="text-sm text-rose-600">
        Could not load document: {(error as Error)?.message}
      </p>
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Link
            href="/"
            className="text-sm text-slate-500 hover:text-slate-700"
          >
            ← All documents
          </Link>
          <h1 className="mt-1 flex flex-wrap items-center gap-3 text-xl font-semibold text-slate-900">
            {doc.filename}
            <StatusBadge status={doc.status} />
          </h1>
          {doc.model_version && (
            <p className="mt-1 text-xs text-slate-500">
              {doc.model_version} · prompt {doc.prompt_version} ·{" "}
              {doc.document_type}
              {doc.run && doc.run.llm_calls > 0 && (
                <>
                  {" "}· {((doc.run.llm_latency_ms ?? 0) / 1000).toFixed(1)}s ·{" "}
                  {doc.run.cost_usd != null ? `$${doc.run.cost_usd.toFixed(4)}` : "cost unknown"}
                </>
              )}
            </p>
          )}
        </div>
        {!isProcessing(doc.status) && (
          <button
            type="button"
            onClick={() => reprocess.mutate()}
            disabled={reprocess.isPending}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            {reprocess.isPending ? "Reprocessing…" : "Reprocess"}
          </button>
        )}
      </div>

      {isProcessing(doc.status) ? (
        <div className="rounded-xl border border-slate-200 bg-white px-6 py-12 text-center text-sm text-slate-500">
          <StatusBadge status={doc.status} />
          <p className="mt-3">Pipeline running… this page updates automatically.</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <div className="space-y-2 lg:sticky lg:top-6 lg:h-[calc(100vh-7rem)]">
            <PageView
              documentId={doc.id}
              pageCount={doc.page_count}
              page={focusPage}
              onPage={setFocusPage}
              field={highlightField}
              onShown={setShownId}
            />
          </div>

          <div className="space-y-8">
            <WorkflowPanel doc={doc} />

            <ReviewForm
              doc={doc}
              onFocusField={showSource}
              shownId={shownId}
            />

            <section>
              <h2 className="mb-3 text-sm font-semibold uppercase tracking-wide text-slate-500">
                Audit Trail
              </h2>
              <div className="rounded-xl border border-slate-200 bg-white p-5">
                <AuditTrail documentId={doc.id} />
              </div>
            </section>
          </div>
        </div>
      )}
    </div>
  );
}
