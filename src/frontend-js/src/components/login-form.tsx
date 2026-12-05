"use client";

import { Briefcase } from "lucide-react";
import { type FormEvent, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { REQUESTED_WITH } from "@/lib/browser";

/** Only a path on this site: `?next=` must never send the user to another address after signing in. */
export function safeNext(value: string | null): string {
  return value && /^\/(?![/\\])/.test(value) ? value : "/";
}

export function LoginForm() {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      const response = await fetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...REQUESTED_WITH },
        body: JSON.stringify({ username: form.get("username"), password: form.get("password") }),
      });
      if (response.ok) {
        // a full load, so the server renders everything as the new user
        window.location.assign(safeNext(new URLSearchParams(window.location.search).get("next")));
        return;
      }
      const body = (await response.json().catch(() => ({}))) as { error?: string };
      setError(body.error ?? "Could not sign in.");
    } catch {
      setError("Could not reach the server.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto flex max-w-sm flex-col gap-6 pt-[12vh]">
      <div className="flex items-center gap-2.5">
        <span className="flex size-9 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-sm">
          <Briefcase className="size-4" aria-hidden="true" />
        </span>
        <h1 className="text-xl font-semibold tracking-tight">Sign in to Fitwise</h1>
      </div>
      <form onSubmit={submit} className="flex flex-col gap-4 rounded-xl border border-border bg-card p-5">
        <label className="flex flex-col gap-1.5 text-sm">
          User name
          <Input name="username" autoComplete="username" autoCapitalize="none" required />
        </label>
        <label className="flex flex-col gap-1.5 text-sm">
          Password
          <Input name="password" type="password" autoComplete="current-password" required />
        </label>
        {error && (
          <p role="alert" className="text-sm text-danger">
            {error}
          </p>
        )}
        <Button type="submit" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </Button>
      </form>
      <p className="text-xs text-muted-foreground">
        What you may do depends on your account: the backend checks it on every tool call.
      </p>
    </div>
  );
}
