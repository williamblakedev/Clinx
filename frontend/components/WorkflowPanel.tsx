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

  const btn =
    "rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-50";

  return (
    <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-5">
      <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
        Workflow
      </h2>

      <div className="text-xs text-slate-500">
        {doc.assigned_to
          ? `Assigned to ${doc.assigned_to === user?.id ? "you" : doc.assigned_to.slice(0, 8)}`
          : "Unassigned"}
        {doc.locked_by &&
          ` · Locked by ${doc.locked_by === user?.id ? "you" : doc.locked_by.slice(0, 8)}`}
      </div>

      {canWrite && (
        <div className="flex flex-wrap gap-2">
          <button className={btn} onClick={() => assignSelf.mutate()} disabled={assignSelf.isPending}>
            Assign to me
          </button>
          {!doc.locked_by && (
            <button className={btn} onClick={() => lock.mutate()} disabled={lock.isPending}>
              Lock & start review
            </button>
          )}
          {doc.locked_by && !lockedByOther && (
            <button className={btn} onClick={() => unlock.mutate()} disabled={unlock.isPending}>
              Unlock
            </button>
          )}
          {hasRole("admin") && doc.status === "validated" && (
            <button
              className="rounded-lg bg-teal-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-teal-700 disabled:opacity-50"
              onClick={() => approve.mutate()}
              disabled={approve.isPending}
            >
              Approve
            </button>
          )}
        </div>
      )}

      {hasRole("admin") && users.data && users.data.length > 0 && (
        <div className="flex items-center gap-2">
          <label className="text-xs text-slate-500">Assign to:</label>
          <select
            className="rounded-md border border-slate-200 px-2 py-1 text-sm"
            defaultValue=""
            onChange={(e) => e.target.value && assignTo.mutate(e.target.value)}
          >
            <option value="" disabled>
              Select user…
            </option>
            {users.data.map((u) => (
              <option key={u.id} value={u.id}>
                {u.email} ({u.role})
              </option>
            ))}
          </select>
        </div>
      )}

      <div className="border-t border-slate-100 pt-3">
        <p className="mb-2 text-xs font-medium text-slate-500">Export</p>
        <div className="flex flex-wrap gap-2">
          {(["json", "csv", "fhir"] as const).map((f) => (
            <button
              key={f}
              className={btn}
              onClick={() => exporting.mutate(f)}
              disabled={!canExport || exporting.isPending}
              title={canExport ? "" : "Validate (or approve) before export"}
            >
              {f.toUpperCase()}
            </button>
          ))}
          <button className={btn} onClick={() => auditExport.mutate("json")}>
            Audit JSON
          </button>
          <button className={btn} onClick={() => auditExport.mutate("pdf")}>
            Audit PDF
          </button>
        </div>
      </div>

      {hasRole("admin") && (
        <div className="border-t border-slate-100 pt-3">
          <button
            className="rounded-lg border border-rose-300 px-3 py-1.5 text-sm text-rose-700 hover:bg-rose-50 disabled:opacity-50"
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

      {actionError && <p className="text-sm text-rose-600">{actionError}</p>}
    </section>
  );
}
