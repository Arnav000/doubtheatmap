import { Suspense } from "react";
import { JoinForm } from "@/components/JoinForm";

export default function JoinPage() {
  return (
    <main className="mx-auto flex w-full max-w-sm flex-1 flex-col justify-center px-6 py-16 text-center">
      <p className="font-mono text-xs uppercase tracking-[0.2em] text-accent">Join a lecture</p>
      <h1 className="mb-8 mt-2 text-2xl font-semibold text-ink">Enter the code on the screen</h1>
      <Suspense>
        <JoinForm />
      </Suspense>
    </main>
  );
}
