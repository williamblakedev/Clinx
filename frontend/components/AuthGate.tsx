"use client";

import { useAuth } from "@/lib/auth";
import { LoginForm } from "./LoginForm";

export function AuthGate({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth();

  if (loading) {
    return <p className="mt-16 text-center text-sm text-slate-500">Loading…</p>;
  }
  if (!user) {
    return <LoginForm />;
  }
  return <>{children}</>;
}
