import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { Suspense, type ReactNode } from "react";
import { callAiService } from "@/lib/ai-service";
import { currentTeacherId } from "@/lib/auth";
import { db } from "@/lib/db";
import { env } from "@/lib/env";
import { isUuid } from "@/lib/paths";
import { Card } from "@/components/ui";

type Rate = { k: number; n: number; rate: number | null };
type Difference = {
  treatment: [number, number];
  control: [number, number];
  diff: number | null;
  ci: [number, number] | null;
  resamples: number;
  skipped: number;
};
type Dashboard = {
  holdout: boolean;
  hotspots: { detected: number; slides: number; explained: number; grid: number; activeStudents: number };
  generation: {
    done: number;
    failed: number;
    pending: number;
    successRate: number | null;
    latencyMs: { p50: number | null; p95: number | null; calls: number };
  };
  review: {
    hotspots: number;
    generated: number;
    approved: number;
    rejected: number;
    approvalRate: number | null;
    meanEditDistance: number | null;
    costUsd: string;
  };
  rejectionReasons: { reason: string; count: number }[];
  explanations: { id: string; slideNumber: number; status: string; views: number; helpful: Rate; stillConfused: Rate }[];
  totals: { views: number; helpful: Rate; stillConfused: Rate };
  pilot: {
    students: number;
    primary: Difference;
    secondary_ai_quiz: Difference;
    still_confused: Record<"treatment" | "control", Rate>;
    attrition: Record<"treatment" | "control", { opened: number; answered_transfer: number; students: number }>;
    armMismatches: number;
    openArmViews: number;
  } | null;
};

const REASONS: Record<string, string> = {
  wrong: "Wrong",
  off_region: "About another part of the slide",
  too_vague: "Too vague",
  too_advanced: "Too advanced",
  other: "Other",
};

const pct = (x: number | null) => (x === null ? "–" : `${(x * 100).toFixed(0)}%`);
const rateText = (r: Rate) => (r.n ? `${pct(r.rate)} (${r.k} of ${r.n})` : "–");
const pp = (x: number) => `${x >= 0 ? "+" : ""}${(x * 100).toFixed(1)} pp`;
const seconds = (ms: number | null) => (ms === null ? "–" : `${(ms / 1000).toFixed(1)} s`);

function Stat({ label, value, note }: { label: string; value: ReactNode; note?: string }) {
  return (
    <div>
      <p className="text-xs uppercase tracking-[0.1em] text-ink-muted">{label}</p>
      <p className="mt-1 text-lg font-semibold text-ink">{value}</p>
      {note && <p className="text-xs text-ink-faint">{note}</p>}
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Card className="mb-6 p-5">
      <h2 className="mb-4 text-base font-semibold text-ink">{title}</h2>
      {children}
    </Card>
  );
}

const TH = "py-1.5 pr-4 text-left text-xs font-medium uppercase tracking-[0.1em] text-ink-muted";
const TD = "py-1.5 pr-4 text-sm text-ink";

function Comparison({ title, d }: { title: string; d: Difference }) {
  const [tk, tn] = d.treatment;
  const [ck, cn] = d.control;
  return (
    <div className="mb-5">
      <h3 className="mb-2 text-sm font-semibold text-ink">{title}</h3>
      <table className="w-full max-w-xl">
        <thead>
          <tr>
            <th className={TH}>Group</th>
            <th className={TH}>Correct</th>
            <th className={TH}>Accuracy</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td className={TD}>Saw the explanation</td>
            <td className={TD}>
              {tk} of {tn}
            </td>
            <td className={TD}>{pct(tn ? tk / tn : null)}</td>
          </tr>
          <tr>
            <td className={TD}>Questions only</td>
            <td className={TD}>
              {ck} of {cn}
            </td>
            <td className={TD}>{pct(cn ? ck / cn : null)}</td>
          </tr>
        </tbody>
      </table>
      <p className="mt-2 text-sm text-ink">
        Difference: <strong>{d.diff === null ? "not enough answers yet" : pp(d.diff)}</strong>
        {d.ci && (
          <>
            , 95% interval {pp(d.ci[0])} to {pp(d.ci[1])}
          </>
        )}
      </p>
    </div>
  );
}

/** The teacher's pilot dashboard for one lecture. Numbers only: no student is named or listed. */
export default function DashboardPage({ params }: PageProps<"/teacher/lectures/[id]/dashboard">) {
  return (
    <Suspense fallback={<p className="text-sm text-ink-muted">Loading the dashboard…</p>}>
      <DashboardDetail params={params} />
    </Suspense>
  );
}

async function DashboardDetail({ params }: { params: Promise<{ id: string }> }) {
  const teacherId = await currentTeacherId();
  if (!teacherId) redirect("/login");
  const { id } = await params;
  if (!isUuid(id) || !env.aiExplainEnabled()) notFound();
  const lecture = await db.lecture.findFirst({ where: { id, teacherId }, select: { name: true } });
  if (!lecture) notFound();

  const res = await callAiService(`/internal/lectures/${id}/dashboard`, teacherId);
  const body = (await res.json().catch(() => null)) as Dashboard | { error?: string } | null;
  const data = res.ok && body && "generation" in body ? body : null;

  return (
    <>
      <div className="mb-8 flex flex-wrap items-baseline justify-between gap-4">
        <div>
          <Link href={`/teacher/lectures/${id}`} className="text-sm text-accent">
            ← {lecture.name}
          </Link>
          <h1 className="mt-2 text-2xl font-semibold text-ink">Pilot dashboard</h1>
        </div>
        {data && (
          <a href={`/api/teacher/lectures/${id}/dashboard?format=csv`} className="text-sm text-accent" download>
            Download the data (CSV, anonymous)
          </a>
        )}
      </div>

      {!data && (
        <p role="alert" className="text-sm text-danger">
          {(body as { error?: string } | null)?.error ?? "Couldn't load the dashboard."}
        </p>
      )}

      {data && (
        <>
          <Section title="Generation">
            <div className="grid grid-cols-2 gap-5 sm:grid-cols-5">
              <Stat
                label="Hotspots"
                value={data.hotspots.detected}
                note={`on ${data.hotspots.slides} slide${data.hotspots.slides === 1 ? "" : "s"}, ${data.hotspots.explained} explained`}
              />
              <Stat
                label="Success rate"
                value={pct(data.generation.successRate)}
                note={`${data.generation.done} done, ${data.generation.failed} failed`}
              />
              <Stat label="Latency p50" value={seconds(data.generation.latencyMs.p50)} />
              <Stat
                label="Latency p95"
                value={seconds(data.generation.latencyMs.p95)}
                note={`${data.generation.latencyMs.calls} model calls`}
              />
              <Stat label="AI cost" value={`$${Number(data.review.costUsd).toFixed(2)}`} />
            </div>
          </Section>

          <Section title="Your review">
            <div className="grid grid-cols-2 gap-5 sm:grid-cols-3">
              <Stat
                label="Approval rate"
                value={pct(data.review.approvalRate)}
                note={`${data.review.approved} approved, ${data.review.rejected} rejected`}
              />
              <Stat
                label="Mean edit distance"
                value={data.review.meanEditDistance === null ? "–" : data.review.meanEditDistance.toFixed(2)}
                note="0 = approved unchanged, 1 = rewritten"
              />
              <div>
                <p className="text-xs uppercase tracking-[0.1em] text-ink-muted">Rejection reasons</p>
                {data.rejectionReasons.length === 0 ? (
                  <p className="mt-1 text-sm text-ink-faint">None</p>
                ) : (
                  <ul className="mt-1 text-sm text-ink">
                    {data.rejectionReasons.map((r) => (
                      <li key={r.reason}>
                        {REASONS[r.reason] ?? r.reason}: {r.count}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          </Section>

          <Section title="Students">
            <div className="mb-5 grid grid-cols-2 gap-5 sm:grid-cols-3">
              <Stat label="Explanations opened" value={data.totals.views} />
              <Stat label="Found it helpful" value={rateText(data.totals.helpful)} note="of those who voted" />
              <Stat label="Still confused" value={rateText(data.totals.stillConfused)} note="of those who opened" />
            </div>
            {data.explanations.length > 0 && (
              <table className="w-full">
                <thead>
                  <tr>
                    <th className={TH}>Slide</th>
                    <th className={TH}>Status</th>
                    <th className={TH}>Opened</th>
                    <th className={TH}>Helpful</th>
                    <th className={TH}>Still confused</th>
                  </tr>
                </thead>
                <tbody>
                  {data.explanations.map((e) => (
                    <tr key={e.id}>
                      <td className={TD}>{e.slideNumber}</td>
                      <td className={TD}>{e.status === "approved" ? "shown" : "withdrawn"}</td>
                      <td className={TD}>{e.views}</td>
                      <td className={TD}>{rateText(e.helpful)}</td>
                      <td className={TD}>{rateText(e.stillConfused)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Section>

          <Section title="Study: did the explanations help?">
            {!data.pilot ? (
              <p className="text-sm text-ink-muted">This lecture isn&rsquo;t run as a study, so there is no comparison.</p>
            ) : (
              <>
                {data.pilot.armMismatches > 0 && (
                  <p role="alert" className="mb-4 text-sm text-danger">
                    {data.pilot.armMismatches} recorded groups don&rsquo;t match the assignment rule. Don&rsquo;t use
                    these numbers until that is explained.
                  </p>
                )}
                <p className="mb-4 text-sm text-ink-muted">
                  {data.pilot.students} students. Each was randomly given the explanation for some regions and only
                  the questions for others. The interval resamples students, and is wide with few of them: read it,
                  not just the difference. This is one lecture; the study&rsquo;s result pools all its lectures.
                </p>
                <Comparison title="Your check question (main measure)" d={data.pilot.primary} />
                <Comparison title="The AI’s questions" d={data.pilot.secondary_ai_quiz} />
                <p className="text-sm text-ink">
                  Still confused: {rateText(data.pilot.still_confused.treatment)} with the explanation,{" "}
                  {rateText(data.pilot.still_confused.control)} with questions only.
                </p>
              </>
            )}
          </Section>
        </>
      )}
    </>
  );
}
