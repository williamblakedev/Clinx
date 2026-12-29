"use client";

import {
  approveDocument,
  assignDocument,
  deleteDocument,
  downloadAudit,
  downloadExport,
  listUsers,
  lockDocument,
  unlockDocument,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { DocumentDetail } from "@/lib/types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";

export function WorkflowPanel({ doc }: { doc: DocumentDetail }) {
  const { user, hasRole } = useAuth();
  const router = useRouter();
  const queryClient = useQueryClient();
  const [actionError, setActionError] = useState<string | null>(null);

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["document", doc.id] });
    queryClient.invalidateQueries({ queryKey: ["documents"] });
    queryClient.invalidateQueries({ queryKey: ["queue"] });
    queryClient.invalidateQueries({ queryKey: ["audit", doc.id] });
  };

  const users = useQuery({
    queryKey: ["users"],
    queryFn: listUsers,
    enabled: hasRole("admin"),
  });

  const onError = (e: unknown) => setActionError((e as Error).message);

  const assignSelf = useMutation({
    mutationFn: () => assignDocument(doc.id, user!.id),
    onSuccess: invalidate,
    onError,
  });
  const lock = useMutation({
    mutationFn: () => lockDocument(doc.id),
    onSuccess: invalidate,
    onError,
  });
  const unlock = useMutation({
    mutationFn: () => unlockDocument(doc.id),
    onSuccess: invalidate,
    onError,
  });
  const approve = useMutation({
    mutationFn: () => approveDocument(doc.id),
    onSuccess: invalidate,
    onError,
  });
  const assignTo = useMutation({
    mutationFn: (uid: string) => assignDocument(doc.id, uid),
    onSuccess: invalidate,
    onError,
  });
  const remove = useMutation({
    mutationFn: () => deleteDocument(doc.id),
    onSuccess: () => {
      invalidate();
      router.push("/");
    },
    onError: (e) => setActionError((e as Error).message),
  });

  const exporting = useMutation({
    mutationFn: (format: "json" | "csv" | "fhir") => downloadExport(doc.id, format),
    onSuccess: invalidate,
    onError: (e) => setActionError((e as Error).message),
  });
  const auditExport = useMutation({
    mutationFn: (format: "json" | "pdf") => downloadAudit(doc.id, format),
    onError: (e) => setActionError((e as Error).message),
  });

  const canWrite = hasRole("admin", "reviewer");
  const lockedByOther = !!doc.locked_by && doc.locked_by !== user?.id;
  const canExport =
    doc.status === "validated" || doc.status === "approved" || doc.status === "exported";

  const who = (id: string) => (id === user?.id ? "you" : users.data?.find((u) => u.id === id)?.email ?? id.slice(0, 8));

  return (
    <section aria-label="Sign-off" className="space-y-4 border-b border-rule pb-6">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <p className="mr-auto text-sm text-ink-2">
          {doc.assigned_to ? `Assigned to ${who(doc.assigned_to)}` : "Not assigned"}
          {doc.locked_by && `, locked by ${who(doc.locked_by)}`}
        </p>
        {canWrite && (
          <>
            {doc.assigned_to !== user?.id && (
              <button type="button" className="btn-quiet" onClick={() => assignSelf.mutate()} disabled={assignSelf.isPending}>
                Assign to me
              </button>
            )}
            {!doc.locked_by && (
              <button type="button" className="btn-quiet" onClick={() => lock.mutate()} disabled={lock.isPending}>
                Lock and start review
              </button>
            )}
            {doc.locked_by && !lockedByOther && (
              <button type="button" className="btn-quiet" onClick={() => unlock.mutate()} disabled={unlock.isPending}>
                Unlock
              </button>
            )}
            {hasRole("admin") && doc.status === "validated" && (
              <button type="button" className="btn" onClick={() => approve.mutate()} disabled={approve.isPending}>
                Approve
              </button>
            )}
          </>
        )}
      </div>

      <details>
        <summary className="cursor-pointer text-sm font-medium">{hasRole("admin") ? "Export, assign or delete" : "Export"}</summary>
        <div className="mt-4 space-y-5">
          <div className="flex flex-wrap items-center gap-2">
            {(["json", "csv", "fhir"] as const).map((f) => (
              <button
                key={f}
                type="button"
                className="btn-quiet"
                onClick={() => exporting.mutate(f)}
                disabled={!canExport || exporting.isPending}
              >
                {f.toUpperCase()}
              </button>
            ))}
            <button type="button" className="btn-quiet" onClick={() => auditExport.mutate("json")}>
              History as JSON
            </button>
            <button type="button" className="btn-quiet" onClick={() => auditExport.mutate("pdf")}>
              History as PDF
            </button>
            {!canExport && <p className="w-full text-sm text-ink-3">Validate the document before exporting its results.</p>}
          </div>
          {hasRole("admin") && (
            <div className="flex flex-wrap items-end justify-between gap-4">
              {users.data && users.data.length > 0 && (
                <label className="text-sm font-medium">
                  Assign to
                  <select
                    className="input mt-1.5"
                    defaultValue=""
                    onChange={(e) => e.target.value && assignTo.mutate(e.target.value)}
                  >
                    <option value="" disabled>
                      Choose a user
                    </option>
                    {users.data.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.email} ({u.role})
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <button
                type="button"
                className="btn-quiet text-stop"
                onClick={() => {
                  if (window.confirm("Soft-delete this document? It will be purged after the retention window.")) {
                    remove.mutate();
                  }
                }}
                disabled={remove.isPending}
              >
                Delete document
              </button>
            </div>
          )}
        </div>
      </details>

      {actionError && (
        <p role="alert" className="text-sm text-stop">
          {actionError}
        </p>
      )}
    </section>
  );
}
