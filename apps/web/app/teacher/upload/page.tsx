import { UploadForm } from "@/components/UploadForm";

export default function UploadPage() {
  return (
    <div className="max-w-lg">
      <h1 className="mb-2 text-2xl font-semibold text-ink">Upload a lecture</h1>
      <p className="mb-8 text-sm text-ink-muted">
        Upload your slides as a PDF. Each page becomes a slide students can mark.
      </p>
      <UploadForm />
    </div>
  );
}
