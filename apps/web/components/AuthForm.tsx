"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { ErrorText, Field, PrimaryButton, postJson } from "@/components/ui";

/** Only same-site relative paths, so `?next=` can't redirect off-site. */
function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/teacher";
}

export function AuthForm({ mode }: { mode: "login" | "signup" }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setPending(true);
    setError("");
    try {
      await postJson(`/api/auth/${mode}`, Object.fromEntries(form));
      router.replace(safeNext(searchParams.get("next")));
      router.refresh();
    } catch (err) {
      setError((err as Error).message);
      setPending(false);
    }
  }

  const isSignup = mode === "signup";
  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4">
      {isSignup && <Field label="Name" name="name" autoComplete="name" required />}
      <Field label="Email" name="email" type="email" autoComplete="email" required />
      <Field
        label="Password"
        name="password"
        type="password"
        autoComplete={isSignup ? "new-password" : "current-password"}
        minLength={isSignup ? 10 : undefined}
        required
      />
      <ErrorText>{error}</ErrorText>
      <PrimaryButton type="submit" disabled={pending}>
        {pending ? "Please wait…" : isSignup ? "Create account" : "Log in"}
      </PrimaryButton>
      <p className="text-center text-sm text-ink-muted">
        {isSignup ? "Already have an account? " : "New here? "}
        <Link href={isSignup ? "/login" : "/signup"} className="font-medium text-accent hover:underline">
          {isSignup ? "Log in" : "Create a teacher account"}
        </Link>
      </p>
    </form>
  );
}
