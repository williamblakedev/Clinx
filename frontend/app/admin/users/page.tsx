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
      <p className="text-sm text-stop">
        Only admins can manage users.
      </p>
    );
  }

  return (
    <div>
      <h1 className="display text-[clamp(2.2rem,1.4rem+3vw,4rem)]">Users</h1>

      <div className="mt-10">
        {isLoading && <p className="text-sm text-ink-2">Loading…</p>}
        {isError && (
          <p role="alert" className="text-sm text-stop">
            {(error as Error).message}
          </p>
        )}
        {data && (
          <div className="relative overflow-x-auto">
            <table className="rows">
              <thead>
                <tr>
                  <th>Email</th>
                  <th className="hidden sm:table-cell">Name</th>
                  <th>Role</th>
                  <th>Access</th>
                </tr>
              </thead>
              <tbody>
                {data.map((u) => (
                  <tr key={u.id}>
                    <td className="break-all font-medium">
                      {u.email}
                      {u.full_name && <span className="block break-normal font-normal text-ink-2 sm:hidden">{u.full_name}</span>}
                    </td>
                    <td className="hidden text-ink-2 sm:table-cell">{u.full_name || "–"}</td>
                    <td>
                      <select
                        aria-label={`Role for ${u.email}`}
                        value={u.role}
                        onChange={(e) => update.mutate({ id: u.id, body: { role: e.target.value as Role } })}
                        className="input w-auto py-1"
                      >
                        {ROLES.map((r) => (
                          <option key={r} value={r}>
                            {r}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <span className={u.is_active ? "text-ok" : "text-ink-3"}>{u.is_active ? "Active" : "Off"}</span>
                      <button
                        type="button"
                        onClick={() => update.mutate({ id: u.id, body: { is_active: !u.is_active } })}
                        className="link block whitespace-nowrap text-sm sm:ml-3 sm:inline"
                      >
                        {u.is_active ? "Turn off" : "Turn on"}
                        <span className="sr-only"> access for {u.email}</span>
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <section className="mt-16 max-w-xl">
        <h2 className="heading text-2xl">Add a user</h2>
        <form
          className="mt-5 grid gap-5 sm:grid-cols-2"
          onSubmit={(e) => {
            e.preventDefault();
            create.mutate();
          }}
        >
          <label className="text-sm font-medium">
            Email
            <input type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} required className="input mt-1.5" />
          </label>
          <label className="text-sm font-medium">
            Full name
            <input autoComplete="off" value={fullName} onChange={(e) => setFullName(e.target.value)} className="input mt-1.5" />
          </label>
          <label className="text-sm font-medium">
            Password
            <input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} required className="input mt-1.5" />
          </label>
          <label className="text-sm font-medium">
            Role
            <select value={role} onChange={(e) => setRole(e.target.value as Role)} className="input mt-1.5">
              {ROLES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </label>
          <div className="sm:col-span-2">
            <button type="submit" disabled={create.isPending} className="btn">
              {create.isPending ? "Creating…" : "Create user"}
            </button>
            {formError && (
              <p role="alert" className="mt-3 text-sm text-stop">
                {formError}
              </p>
            )}
          </div>
        </form>
      </section>
    </div>
  );
}
