"use client";

import { useRouter } from "next/navigation";
import { upload } from "@vercel/blob/client";
import { useState, type FormEvent } from "react";
import { ErrorText, Field, PrimaryButton, postJson } from "@/components/ui";

export function UploadForm({ uploadPrefix }: { uploadPrefix: string }) {
  const router = useRouter();
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState("");
  const [stage, setStage] = useState<"idle" | "uploading" | "saving">("idle");
  const [progress, setProgress] = useState(0);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file) return setError("Choose a PDF to upload.");
    const form = new FormData(event.currentTarget);
    setError("");
    try {
      setStage("uploading");
      const pathname = `${uploadPrefix}${crypto.randomUUID()}.pdf`;
      await upload(pathname, file, {
        access: "public",
        handleUploadUrl: "/api/teacher/uploads",
        contentType: "application/pdf",
        onUploadProgress: ({ percentage }) => setProgress(Math.round(percentage)),
      });
      setStage("saving");
      const { lecture } = await postJson<{ lecture: { id: string } }>("/api/teacher/lectures", {
        name: form.get("name"),
        topic: form.get("topic"),
        pathname,
      });
      router.push(`/teacher/lectures/${lecture.id}`);
    } catch (err) {
      setError((err as Error).message);
      setStage("idle");
      setProgress(0);
    }
  }

  const busy = stage !== "idle";
  return (
    <form onSubmit={onSubmit} className="flex flex-col gap-4">
      <Field label="Lecture name" name="name" placeholder="Entropy and the second law" required maxLength={200} />
      <Field label="Topic" name="topic" placeholder="Thermodynamics" required maxLength={200} />
      <label className="flex flex-col gap-1.5 text-sm">
        <span className="font-medium text-ink">Slides (PDF)</span>
        <input
          type="file"
          accept="application/pdf"
          required
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          className="rounded-lg border border-dashed border-line bg-surface px-3 py-6 text-ink-muted file:mr-3 file:rounded-full file:border-0 file:bg-accent/10 file:px-3 file:py-1.5 file:text-accent"
        />
      </label>
      {stage === "uploading" && (
        <div className="h-2 overflow-hidden rounded-full bg-line" aria-label={`Upload ${progress}%`}>
          <div className="h-full bg-accent transition-all" style={{ width: `${progress}%` }} />
        </div>
      )}
      <ErrorText>{error}</ErrorText>
      <PrimaryButton type="submit" disabled={busy}>
        {stage === "uploading" ? `Uploading… ${progress}%` : stage === "saving" ? "Checking the PDF…" : "Upload"}
      </PrimaryButton>
    </form>
  );
}
