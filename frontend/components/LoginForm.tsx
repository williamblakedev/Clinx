"use client";

import { AuthError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useState } from "react";

export function LoginForm() {
  const { login } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await login(email, password);
    } catch (err) {
      setError(err instanceof AuthError ? "Wrong email or password." : (err as Error).message || "Could not sign in.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="pt-[8vh]">
      <h1 className="display text-[clamp(2.5rem,1.5rem+4.2vw,5.25rem)]">Sign in</h1>
      <form className="mt-10 max-w-sm space-y-5" onSubmit={onSubmit}>
        <label className="block text-sm font-medium">
          Email
          <input
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            autoComplete="username"
            required
            className="input mt-1.5"
          />
        </label>
        <label className="block text-sm font-medium">
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
            required
            className="input mt-1.5"
          />
        </label>
        {error && (
          <p role="alert" className="text-sm text-stop">
            {error}
          </p>
        )}
        <button type="submit" disabled={busy} className="btn w-full">
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </div>
  );
}
