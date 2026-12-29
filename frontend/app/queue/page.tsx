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
    <div>
      <h1 className="display text-[clamp(2.2rem,1.4rem+3vw,4rem)]">Review queue</h1>
      <div className="mt-5 flex flex-wrap items-baseline justify-between gap-x-8 gap-y-3">
        <p className="prose-body">Documents that are waiting for a reviewer, or being reviewed now.</p>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" className="accent-ink" checked={mine} onChange={(e) => setMine(e.target.checked)} />
          Only mine
        </label>
      </div>

      <div className="mt-10">
        {isLoading && <p className="text-sm text-ink-2">Loading queue…</p>}
        {isError && (
          <p role="alert" className="text-sm text-stop">
            {(error as Error).message}
          </p>
        )}
        {data && data.length === 0 && (
          <p className="border-t border-rule pt-6 text-ink-2">Nothing is waiting for review.</p>
        )}
        {data && data.length > 0 && (
          <table className="rows">
            <thead>
              <tr>
                <th>Document</th>
                <th>Status</th>
                <th className="hidden sm:table-cell">Assigned to</th>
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
                  <td className="hidden text-ink-2 sm:table-cell">
                    {doc.assigned_to ? (doc.assigned_to === user?.id ? "You" : doc.assigned_to.slice(0, 8)) : "Nobody"}
                    {doc.locked_by && ", locked"}
                  </td>
                  <td className="text-right">
                    <Link href={`/documents/${doc.id}`} className="link">
                      Open<span className="sr-only"> {doc.filename}</span>
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
