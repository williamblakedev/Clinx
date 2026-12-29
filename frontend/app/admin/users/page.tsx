"use client";

import { createUser, listUsers, updateUser } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Role } from "@/lib/types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

const ROLES: Role[] = ["admin", "reviewer", "viewer", "assistant"];

export default function AdminUsersPage() {
  const { hasRole } = useAuth();
  const queryClient = useQueryClient();
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<Role>("reviewer");
  const [formError, setFormError] = useState<string | null>(null);

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["users"],
    queryFn: listUsers,
    enabled: hasRole("admin"),
  });

  const create = useMutation({
    mutationFn: () =>
      createUser({ email, password, full_name: fullName, role }),
    onSuccess: () => {
      setEmail("");
      setFullName("");
      setPassword("");
      setRole("reviewer");
      setFormError(null);
      queryClient.invalidateQueries({ queryKey: ["users"] });
    },
    onError: (e) => setFormError((e as Error).message),
  });

  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: { role?: Role; is_active?: boolean } }) =>
      updateUser(id, body),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["users"] }),
  });

  if (!hasRole("admin")) {
    return (
      <p className="text-sm text-rose-600">
        Admin access required to manage users.
      </p>
    );
  }

  return (
    <div className="space-y-8">
      <section>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
          User Management
        </h1>
        <p className="mt-1 text-sm text-slate-500">
          Create users and manage roles within your organization.
        </p>
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-5">
        <h2 className="text-sm font-semibold text-slate-700">Add user</h2>
        <form
          className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-5"
          onSubmit={(e) => {
            e.preventDefault();
            create.mutate();
          }}
        >
          <input
            placeholder="Email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
            className="rounded-md border border-slate-200 px-3 py-2 text-sm sm:col-span-2"
          />
          <input
            placeholder="Full name"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            className="rounded-md border border-slate-200 px-3 py-2 text-sm"
          />
          <input
            placeholder="Password"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            className="rounded-md border border-slate-200 px-3 py-2 text-sm"
          />
          <select
            value={role}
            onChange={(e) => setRole(e.target.value as Role)}
            className="rounded-md border border-slate-200 px-3 py-2 text-sm"
          >
            {ROLES.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
          <button
            type="submit"
            disabled={create.isPending}
            className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700 disabled:opacity-50 sm:col-span-5"
          >
            {create.isPending ? "Creating…" : "Create user"}
          </button>
        </form>
        {formError && <p className="mt-2 text-sm text-rose-600">{formError}</p>}
      </section>

      <section className="space-y-3">
        <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
          Users
        </h2>
        {isLoading && <p className="text-sm text-slate-500">Loading…</p>}
        {isError && (
          <p className="text-sm text-rose-600">{(error as Error).message}</p>
        )}
        {data && (
          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-4 py-3">Email</th>
                  <th className="px-4 py-3">Name</th>
                  <th className="px-4 py-3">Role</th>
                  <th className="px-4 py-3">Active</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.map((u) => (
                  <tr key={u.id}>
                    <td className="px-4 py-3 font-medium text-slate-800">
                      {u.email}
                    </td>
                    <td className="px-4 py-3 text-slate-600">{u.full_name || "—"}</td>
                    <td className="px-4 py-3">
                      <select
                        value={u.role}
                        onChange={(e) =>
                          update.mutate({
                            id: u.id,
                            body: { role: e.target.value as Role },
                          })
                        }
                        className="rounded-md border border-slate-200 px-2 py-1 text-sm"
                      >
                        {ROLES.map((r) => (
                          <option key={r} value={r}>
                            {r}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        onClick={() =>
                          update.mutate({
                            id: u.id,
                            body: { is_active: !u.is_active },
                          })
                        }
                        className={`rounded px-2 py-1 text-xs font-medium ${
                          u.is_active
                            ? "bg-emerald-100 text-emerald-700"
                            : "bg-slate-100 text-slate-500"
                        }`}
                      >
                        {u.is_active ? "Active" : "Inactive"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
