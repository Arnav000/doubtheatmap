import type { TextStatus } from "@/lib/generated/prisma/enums";

const LABELS: Record<TextStatus, { text: string; className: string }> = {
  pending: { text: "Reading slides…", className: "bg-line text-ink-muted" },
  running: { text: "Reading slides…", className: "bg-line text-ink-muted" },
  done: { text: "Slides ready", className: "bg-accent/10 text-accent" },
  failed: { text: "Couldn't read slide text", className: "bg-danger/10 text-danger" },
};

export function TextStatusBadge({ status }: { status: TextStatus }) {
  const { text, className } = LABELS[status];
  return <span className={`rounded-full px-2.5 py-1 text-xs font-medium ${className}`}>{text}</span>;
}
