import { Suspense } from "react";
import { redirect } from "next/navigation";
import { UploadForm } from "@/components/UploadForm";
import { currentTeacherId } from "@/lib/auth";
import { teacherUploadPrefix } from "@/lib/upload";

async function Form() {
  const teacherId = await currentTeacherId();
  if (!teacherId) redirect("/login");
  return <UploadForm uploadPrefix={teacherUploadPrefix(teacherId)} />;
}

export default function UploadPage() {
  return (
    <div className="max-w-lg">
      <h1 className="mb-2 text-2xl font-semibold text-ink">Upload a lecture</h1>
      <p className="mb-8 text-sm text-ink-muted">
        Upload your slides as a PDF. Each page becomes a slide students can mark.
      </p>
      <Suspense fallback={null}>
        <Form />
      </Suspense>
    </div>
  );
}
