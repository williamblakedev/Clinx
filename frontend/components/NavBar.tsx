"use client";

import { useAuth } from "@/lib/auth";
import Link from "next/link";

export function NavBar() {
  const { user, logout } = useAuth();

  return (
    <header className="border-b border-slate-200 bg-white">
      <div className="mx-auto flex max-w-7xl items-center justify-between px-6 py-4">
        <div className="flex items-center gap-6">
          <Link href="/" className="flex items-center gap-2">
            <span className="grid h-8 w-8 place-items-center rounded-lg bg-brand-600 text-sm font-bold text-white">
              Cx
            </span>
            <span className="text-lg font-semibold tracking-tight">Clinx</span>
          </Link>
          {user && (
            <nav className="hidden items-center gap-4 text-sm text-slate-600 sm:flex">
              <Link href="/" className="hover:text-slate-900">
                Documents
              </Link>
              <Link href="/queue" className="hover:text-slate-900">
                Review Queue
              </Link>
              <Link href="/metrics" className="hover:text-slate-900">
                Metrics
              </Link>
              {user.role === "admin" && (
                <Link href="/admin/users" className="hover:text-slate-900">
                  Users
                </Link>
              )}
            </nav>
          )}
        </div>
        {user && (
          <div className="flex items-center gap-3 text-sm">
            <span className="text-slate-500">
              {user.email}
              <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-xs font-medium text-slate-600">
                {user.role}
              </span>
            </span>
            <button
              type="button"
              onClick={logout}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-50"
            >
              Sign out
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
