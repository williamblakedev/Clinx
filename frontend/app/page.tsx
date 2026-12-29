"use client";

import { DocumentList } from "@/components/DocumentList";
import { UploadDropzone } from "@/components/UploadDropzone";
import { useAuth } from "@/lib/auth";

export default function HomePage() {
  const { hasRole } = useAuth();
  const canUpload = hasRole("admin", "reviewer");

  return (
    <div className="space-y-8">
      <section>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
          Clinical Documents
        </h1>
        <p className="mt-1 text-sm text-slate-500">
          Upload clinical PDFs to extract structured data. Every value is
          confidence-scored, reviewable, and fully traceable to its source.
        </p>
      </section>

      {canUpload && <UploadDropzone />}

      <section className="space-y-3">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
          Documents
        </h2>
        <DocumentList />
      </section>
    </div>
  );
}
