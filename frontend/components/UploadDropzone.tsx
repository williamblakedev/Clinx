"use client";

import { uploadDocument } from "@/lib/api";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";

export function UploadDropzone() {
  const queryClient = useQueryClient();
  const [dragging, setDragging] = useState(false);

  const mutation = useMutation({
    mutationFn: (file: File) => uploadDocument(file),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["documents"] });
    },
  });

  const onFiles = useCallback(
    (files: FileList | null) => {
      if (!files || files.length === 0) return;
      Array.from(files).forEach((f) => mutation.mutate(f));
    },
    [mutation]
  );

  return (
    <div className="mt-8">
      <label
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          onFiles(e.dataTransfer.files);
        }}
        className={`flex cursor-pointer flex-wrap items-center gap-x-5 gap-y-3 border border-dashed p-6 focus-within:border-solid focus-within:border-ink hover:border-ink ${
          dragging ? "border-ink bg-field" : "border-rule-strong"
        }`}
      >
        <span className="btn">Choose PDFs</span>
        <span className="text-ink-2">or drop them here. Scans work too.</span>
        <input
          type="file"
          accept="application/pdf"
          multiple
          className="sr-only"
          onChange={(e) => onFiles(e.target.files)}
        />
      </label>
      {mutation.isPending && (
        <p role="status" className="mt-3 text-sm text-ink-2">
          Uploading…
        </p>
      )}
      {mutation.isError && (
        <p role="alert" className="mt-3 text-sm text-stop">
          Upload failed: {(mutation.error as Error).message}
        </p>
      )}
    </div>
  );
}
