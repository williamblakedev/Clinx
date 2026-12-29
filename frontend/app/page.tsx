"use client";

import { DocumentList } from "@/components/DocumentList";
import { UploadDropzone } from "@/components/UploadDropzone";
import { useAuth } from "@/lib/auth";

export default function HomePage() {
  const { hasRole } = useAuth();
  const canUpload = hasRole("admin", "reviewer");

  return (
    <div>
      <h1 className="display text-[clamp(2.2rem,1.4rem+3vw,4rem)]">Documents</h1>
      <p className="prose-body mt-5 max-w-[38rem]">
        Upload a lab report as a PDF. Every value links back to its place on the page, and the doubtful ones are marked for you to check.
      </p>
      {canUpload && <UploadDropzone />}
      <div className="mt-12">
        <DocumentList />
      </div>
    </div>
  );
}
