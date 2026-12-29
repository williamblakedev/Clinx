"use client";

import { useAuth } from "@/lib/auth";
import { LoginForm } from "./LoginForm";

export function AuthGate({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth();

  if (loading) {
    return <p className="text-sm text-ink-2">Loading…</p>;
  }
  if (!user) {
    return <LoginForm />;
  }
  return <>{children}</>;
}
