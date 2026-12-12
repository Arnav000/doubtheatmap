"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { ErrorText, Field, PrimaryButton, postJson } from "@/components/ui";

interface SignedUpload {
  publicId: string;
  maxBytes: number;
  uploadUrl: string;
  fields: Record<string, string | number>;
}

/** Uploads straight to Cloudinary with progress, so no PDF bytes pass through
 * a Vercel function (whose request body limit is far below a lecture deck). */
function uploadToCloudinary(signed: SignedUpload, file: File, onProgress: (pct: number) => void): Promise<void> {
  const body = new FormData();
  for (const [key, value] of Object.entries(signed.fields)) body.append(key, String(value));
  body.append("file", file);

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", signed.uploadUrl);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new Error("The upload failed. Check the file and try again."));
    xhr.onerror = () => reject(new Error("The upload failed. Check your connection and try again."));
    xhr.send(body);
  });
}

export function UploadForm() {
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
      const signed = await postJson<SignedUpload>("/api/teacher/uploads/sign");
      // Early check for a friendlier message; the server re-checks the real size.
      if (file.size > signed.maxBytes) {
        throw new Error(`The PDF is larger than ${Math.round(signed.maxBytes / (1024 * 1024))} MB.`);
      }
      setStage("uploading");
      await uploadToCloudinary(signed, file, setProgress);
      setStage("saving");
      const { lecture } = await postJson<{ lecture: { id: string } }>("/api/teacher/lectures", {
        name: form.get("name"),
        topic: form.get("topic"),
        publicId: signed.publicId,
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
