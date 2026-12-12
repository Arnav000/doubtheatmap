"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { ErrorText, PrimaryButton, postJson } from "@/components/ui";
import { JOIN_CODE_LENGTH, normaliseJoinCode } from "@/lib/join-code-client";

export function JoinForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [code, setCode] = useState(() => normaliseJoinCode(searchParams.get("code") ?? ""));
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    setError("");
    try {
      const { code: joined } = await postJson<{ code: string }>("/api/join", { code });
      router.push(`/l/${joined}`);
    } catch (err) {
      setError((err as Error).message);
      setPending(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4">
      <input
        value={code}
        onChange={(e) => {
          setCode(normaliseJoinCode(e.target.value));
          setError("");
        }}
        aria-label="Join code"
        placeholder="ABC234"
        autoFocus
        autoCapitalize="characters"
        autoComplete="off"
        className="rounded-lg border border-line bg-surface px-4 py-3 text-center font-mono text-2xl tracking-[0.3em] text-ink outline-none focus:border-accent"
      />
      <ErrorText>{error}</ErrorText>
      <PrimaryButton type="submit" disabled={pending || code.length !== JOIN_CODE_LENGTH}>
        {pending ? "Joining…" : "Join"}
      </PrimaryButton>
    </form>
  );
}
