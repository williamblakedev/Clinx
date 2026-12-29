"use client";

import { AuthError, fetchDocumentFileBlob } from "@/lib/api";
import { useEffect, useState } from "react";

export function PdfViewer({
  documentId,
  page,
}: {
  documentId: string;
  page?: number | null;
}) {
  const [src, setSrc] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let objectUrl: string | null = null;
    let cancelled = false;

    setError(null);
    setSrc(null);

    fetchDocumentFileBlob(documentId)
      .then((blob) => {
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setSrc(objectUrl);
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof AuthError) {
          setError("Session expired — please sign in again.");
        } else {
          setError((err as Error).message);
        }
      });

    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [documentId]);

  const iframeSrc = src ? `${src}${page ? `#page=${page}` : ""}` : undefined;

  if (error) {
    return (
      <div className="flex min-h-[70vh] items-center justify-center rounded-xl border border-rose-200 bg-rose-50 p-6 text-sm text-rose-700">
        Could not load PDF: {error}
      </div>
    );
  }

  if (!iframeSrc) {
    return (
      <div className="flex min-h-[70vh] items-center justify-center rounded-xl border border-slate-200 bg-white text-sm text-slate-500">
        Loading PDF…
      </div>
    );
  }

  return (
    <div className="h-full w-full overflow-hidden rounded-xl border border-slate-200 bg-white">
      <iframe
        key={iframeSrc}
        src={iframeSrc}
        title="Source document"
        className="h-full min-h-[70vh] w-full"
      />
    </div>
  );
}
