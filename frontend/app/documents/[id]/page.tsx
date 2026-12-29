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
    return <p className="text-sm text-ink-2">Loading document…</p>;
  }
  if (isError || !doc) {
    return (
      <p className="text-sm text-stop">
        Could not load document: {(error as Error)?.message}
      </p>
    );
  }

  return (
    <div className="space-y-5">
      <div>
        <div className="flex min-h-9 items-center justify-between gap-4">
          <Link href="/" className="link text-sm">
            All documents
          </Link>
          {!isProcessing(doc.status) && (
            <button
              type="button"
              onClick={() => reprocess.mutate()}
              disabled={reprocess.isPending}
              className="btn-quiet"
            >
              {reprocess.isPending ? "Reprocessing…" : "Reprocess"}
            </button>
          )}
        </div>
        <h1 className="heading mt-2 flex flex-wrap items-baseline gap-x-5 gap-y-1 break-all text-2xl sm:text-3xl">
          {doc.filename}
          <StatusBadge status={doc.status} />
        </h1>
      </div>

      {isProcessing(doc.status) ? (
        <div className="border-t border-rule pt-8 text-ink-2">
          <StatusBadge status={doc.status} />
          <p className="mt-3">Reading the document. This page updates by itself.</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-x-10 gap-y-3 lg:grid-cols-2">
          <div className="sticky top-0 z-10 -mx-4 bg-bg px-4 py-2 sm:mx-0 sm:px-0 lg:top-4 lg:h-[calc(100vh-2rem)] lg:py-0">
            <PageView
              documentId={doc.id}
              pageCount={doc.page_count}
              page={focusPage}
              onPage={setFocusPage}
              field={highlightField}
              onShown={setShownId}
            />
          </div>

          <div className="flex min-w-0 flex-col gap-8">
            {/* On a phone the values come first, so they show under the page. */}
            <div className="max-lg:order-1">
              <WorkflowPanel doc={doc} />
            </div>

            <ReviewForm
              doc={doc}
              onFocusField={showSource}
              shownId={shownId}
            />

            <section className="max-lg:order-2">
              <h2 className="heading mb-4 text-lg">
                Record of changes
              </h2>
              {doc.model_version && (
                <p className="mb-4 text-sm text-ink-2">
                  Read by {doc.model_version.split(":").pop()} with prompt {doc.prompt_version}, as a{" "}
                  {(doc.document_type ?? "unknown document").replace(/_/g, " ")} ({doc.extraction_method}).
                  {doc.run && doc.run.llm_calls > 0 && (
                    <>
                      {" "}It took {((doc.run.llm_latency_ms ?? 0) / 1000).toFixed(1)} seconds and{" "}
                      {doc.run.cost_usd != null ? `cost $${doc.run.cost_usd.toFixed(4)}` : "the cost is unknown"}.
                    </>
                  )}
                </p>
              )}
              <AuditTrail documentId={doc.id} />
            </section>
          </div>
        </div>
      )}
    </div>
  );
}
