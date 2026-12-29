"use client";

import { StatusBadge } from "@/components/StatusBadge";
import { reviewQueue } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

export default function QueuePage() {
  const { user } = useAuth();
  const [mine, setMine] = useState(false);

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["queue", mine],
    queryFn: () => reviewQueue(mine ? { assignee: "me" } : undefined),
    refetchInterval: 5000,
  });

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
            Review Queue
          </h1>
          <p className="mt-1 text-sm text-slate-500">
            Documents awaiting review or currently in review.
          </p>
        </div>
        <label className="flex items-center gap-2 text-sm text-slate-600">
          <input
            type="checkbox"
            checked={mine}
            onChange={(e) => setMine(e.target.checked)}
          />
          Assigned to me
        </label>
      </div>

      {isLoading && <p className="text-sm text-slate-500">Loading queue…</p>}
      {isError && (
        <p className="text-sm text-rose-600">{(error as Error).message}</p>
      )}
      {data && data.length === 0 && (
        <p className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-center text-sm text-slate-500">
          Queue is empty.
        </p>
      )}
      {data && data.length > 0 && (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-3">Document</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Assigned</th>
                <th className="px-4 py-3">Locked</th>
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
                  <td className="px-4 py-3 text-slate-500">
                    {doc.assigned_to
                      ? doc.assigned_to === user?.id
                        ? "You"
                        : doc.assigned_to.slice(0, 8)
                      : "—"}
                  </td>
                  <td className="px-4 py-3 text-slate-500">
                    {doc.locked_by ? "🔒" : "—"}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <Link
                      href={`/documents/${doc.id}`}
                      className="font-medium text-brand-600 hover:text-brand-700"
                    >
                      Open →
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
