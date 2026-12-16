"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { AlertCircle } from "lucide-react";
import { PipelineKanban } from "@/components/signal/PipelineKanban";
import { Button, EmptyState, PageHeader, SectionCard, Skeleton } from "@/components/signal/ui";
import { api } from "@/lib/api";
import { KANBAN_COLUMNS, type KanbanColumnId } from "@/lib/kanban";
import type { DashboardStats, Job } from "@/lib/types";

/** Statuses in pipeline order (archived roles are not part of these charts). */
const STATUS_ORDER = [
  "discovered",
  "reviewing",
  "applied",
  "assessment",
  "interviewing",
  "waitlist",
  "offer",
  "rejected",
] as const;

const STATUS_LABELS: Record<string, string> = {
  discovered: "Discovered",
  reviewing: "Ready to apply",
  applied: "Applied",
  assessment: "Assessment",
  interviewing: "Interview",
  waitlist: "Waitlist",
  offer: "Offer",
  rejected: "Rejected",
};

/** Each status wears the colour of its board stage, so the split matches the board below. */
const STATUS_STAGE: Record<string, KanbanColumnId> = {
  discovered: "discovered",
  reviewing: "pipeline_complete",
  applied: "applied",
  assessment: "assessment",
  interviewing: "interview",
  waitlist: "interview",
  offer: "job_offered",
  rejected: "rejected",
};

const FALLBACK_COLOR = "#94a3b8";

function stageColor(status: string): string {
  const stage = STATUS_STAGE[status];
  return KANBAN_COLUMNS.find((c) => c.id === stage)?.color ?? FALLBACK_COLOR;
}

function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status.charAt(0).toUpperCase() + status.slice(1).replace(/_/g, " ");
}

/** "6.3%", "34%", "0%"; empty when there is nothing to compare against. */
function percent(part: number, whole: number): string {
  if (!whole) return "";
  const value = (part / whole) * 100;
  if (value === 0) return "0%";
  if (value < 10) return `${Number(value.toFixed(1))}%`;
  return `${Math.round(value)}%`;
}

type FunnelStep = { key: string; label: string; count: number; title: string };

function funnelSteps(stats: DashboardStats): {
  steps: FunnelStep[];
  applied: number;
  rejected: number;
  waiting: number;
} {
  const n = (k: string) => stats.jobs_by_status[k] ?? 0;
  const discovered = STATUS_ORDER.reduce((sum, k) => sum + n(k), 0);
  const offer = n("offer");
  const interview = n("interviewing") + n("waitlist") + offer;
  const assessment = n("assessment") + interview;
  const applied = n("applied") + assessment + n("rejected");
  const steps: FunnelStep[] = [
    { key: "discovered", label: "Discovered", count: discovered, title: "Every role in your pipeline" },
    { key: "applied", label: "Applied", count: applied, title: "Applied, including roles that moved on or were rejected" },
    { key: "assessment", label: "Assessment", count: assessment, title: "Reached an assessment or a later stage" },
    { key: "interview", label: "Interview", count: interview, title: "Reached an interview or an offer" },
    { key: "offer", label: "Offer", count: offer, title: "Offers" },
  ];
  return { steps, applied, rejected: n("rejected"), waiting: n("applied") };
}

function StatTile({ label, value, hint }: { label: string; value: number; hint?: string }) {
  return (
    <div className="glass min-w-0 rounded-2xl px-3 py-2.5">
      <p className="truncate text-[11px] font-medium text-muted">{label}</p>
      <p className="mt-0.5 text-xl font-semibold leading-tight text-heading">{value.toLocaleString()}</p>
      <p className="mt-0.5 h-4 truncate text-[11px] text-muted" title={hint}>
        {hint ?? ""}
      </p>
    </div>
  );
}

function FunnelCard({ stats }: { stats: DashboardStats }) {
  const { steps, applied, rejected, waiting } = funnelSteps(stats);
  const max = Math.max(1, steps[0].count);

  return (
    <SectionCard
      title="Application funnel"
      description="Roles that reached each stage, by current status. The share is of the stage above."
      tight
      className="min-w-0"
    >
      <table className="w-full table-fixed border-separate border-spacing-y-1 text-xs">
        <thead>
          <tr className="text-[11px] text-muted">
            <th scope="col" className="w-[5.5rem] pb-0.5 text-left font-medium">
              Stage
            </th>
            <th scope="col" className="pb-0.5">
              <span className="sr-only">Bar</span>
            </th>
            <th scope="col" className="w-14 pb-0.5 text-right font-medium">
              Roles
            </th>
            <th scope="col" className="w-[4.5rem] pb-0.5 text-right font-medium">
              Moved on
            </th>
          </tr>
        </thead>
        <tbody>
          {steps.map((step, i) => {
            const prev = i > 0 ? steps[i - 1] : null;
            const share = prev ? percent(step.count, prev.count) : "";
            const width = step.count ? `${Math.max((step.count / max) * 100, 0.75)}%` : "0%";
            return (
              <tr key={step.key} title={step.title}>
                <th scope="row" className="truncate py-0.5 text-left font-medium text-body">
                  {step.label}
                </th>
                <td className="px-2">
                  <div className="h-2 rounded-r-[4px] bg-sky-500/10 dark:bg-sky-400/10" aria-hidden>
                    <div
                      className="h-full rounded-r-[4px] bg-sky-600 dark:bg-sky-400"
                      style={{ width }}
                    />
                  </div>
                </td>
                <td className="text-right font-semibold tabular-nums text-heading">
                  {step.count.toLocaleString()}
                </td>
                <td
                  className="text-right tabular-nums text-muted"
                  title={prev && share ? `${share} of ${prev.label.toLowerCase()} roles` : undefined}
                >
                  {share}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {applied > 0 ? (
        <p className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 border-t glass-divider pt-2 text-[11px] text-muted">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full" style={{ backgroundColor: stageColor("rejected") }} aria-hidden />
            <span>
              <span className="font-semibold tabular-nums text-heading">{rejected.toLocaleString()}</span> rejected
              {rejected ? ` (${percent(rejected, applied)} of applications)` : ""}
            </span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full" style={{ backgroundColor: stageColor("applied") }} aria-hidden />
            <span>
              <span className="font-semibold tabular-nums text-heading">{waiting.toLocaleString()}</span> with no
              answer yet
            </span>
          </span>
        </p>
      ) : null}
    </SectionCard>
  );
}

function StatusCard({ stats }: { stats: DashboardStats }) {
  const known = new Set<string>(STATUS_ORDER);
  const keys = [
    ...STATUS_ORDER,
    ...Object.keys(stats.jobs_by_status).filter((k) => !known.has(k) && k !== "archived"),
  ];
  const rows = keys
    .map((key) => ({
      key,
      label: statusLabel(key),
      count: stats.jobs_by_status[key] ?? 0,
      color: known.has(key) ? stageColor(key) : FALLBACK_COLOR,
    }))
    .filter((r) => r.count > 0);
  const total = rows.reduce((sum, r) => sum + r.count, 0);

  return (
    <SectionCard title="Where roles stand" description="Every role by its current status." tight className="min-w-0">
      {total === 0 ? (
        <EmptyState title="No roles yet" description="Run Scout or add a role to see the split." className="py-6" />
      ) : (
        <>
          <div
            role="img"
            aria-label={rows.map((r) => `${r.label}: ${r.count}`).join(", ")}
            className="flex h-2 w-full gap-0.5 overflow-hidden rounded-full"
          >
            {rows.map((r) => (
              <div
                key={r.key}
                className="h-full"
                title={`${r.label}: ${r.count.toLocaleString()} (${percent(r.count, total)})`}
                style={{ flexGrow: r.count, flexBasis: 0, minWidth: 3, backgroundColor: r.color }}
              />
            ))}
          </div>
          <ul className="mt-3 space-y-1.5">
            {rows.map((r) => (
              <li key={r.key} className="flex items-center gap-2 text-xs">
                <span className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: r.color }} aria-hidden />
                <span className="min-w-0 flex-1 truncate text-body">{r.label}</span>
                <span className="font-semibold tabular-nums text-heading">{r.count.toLocaleString()}</span>
                <span className="w-11 text-right tabular-nums text-muted">{percent(r.count, total)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </SectionCard>
  );
}

function OutreachCard({ stats }: { stats: DashboardStats }) {
  const rows = [
    { label: "Drafts ready", value: stats.pending_outreach, title: "People with a draft you haven’t sent" },
    { label: "People found", value: stats.total_contacts, title: "Contacts at the companies you track" },
    { label: "Companies", value: stats.companies_total, title: "Companies behind your roles" },
  ];
  return (
    <SectionCard
      title="Outreach"
      tight
      className="min-w-0"
      action={
        <Link
          href="/outreach"
          className="rounded text-[11px] font-semibold text-sky-700 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-sky-300"
        >
          Open Send
        </Link>
      }
    >
      <dl className="divide-y divide-slate-500/10 dark:divide-white/[0.06]">
        {rows.map((r) => (
          <div key={r.label} className="flex items-baseline justify-between gap-3 py-2 first:pt-0" title={r.title}>
            <dt className="text-xs text-muted">{r.label}</dt>
            <dd className="text-sm font-semibold tabular-nums text-heading">{r.value.toLocaleString()}</dd>
          </div>
        ))}
      </dl>
    </SectionCard>
  );
}

function AnalyticsSkeleton() {
  return (
    <div className="page-fit mx-auto w-full max-w-[1400px] gap-2" aria-busy="true" aria-label="Loading analytics">
      <Skeleton className="h-[3.75rem] w-full shrink-0 rounded-2xl" />
      <div className="grid shrink-0 grid-cols-3 gap-2 lg:grid-cols-6">
        {Array.from({ length: 6 }, (_, i) => (
          <Skeleton key={i} className="h-[4.5rem] rounded-2xl" />
        ))}
      </div>
      <div className="grid shrink-0 grid-cols-1 gap-2 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)_minmax(13rem,0.65fr)]">
        <Skeleton className="h-56 rounded-2xl" />
        <Skeleton className="h-56 rounded-2xl" />
        <Skeleton className="h-56 rounded-2xl" />
      </div>
      <Skeleton className="min-h-[16rem] flex-1 rounded-2xl" />
    </div>
  );
}

export default function AnalyticsPage() {
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [scoutJobs, setScoutJobs] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);

  const load = useCallback(() => {
    Promise.all([api.dashboard(), api.jobs()])
      .then(([d, j]) => {
        setStats(d.stats);
        setScoutJobs(d.stats.scout_jobs);
        setJobs(j.jobs);
        setLoadError(null);
      })
      .catch((e: unknown) => setLoadError(e instanceof Error ? e.message : String(e)));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const boardJobs = useMemo(
    () => jobs.filter((j) => j.status !== "archived"),
    [jobs],
  );

  if (loadError && !stats) {
    return (
      <div className="mx-auto max-w-md py-16">
        <EmptyState
          icon={<AlertCircle className="h-4 w-4 text-rose-500" />}
          title="Couldn’t load analytics"
          description="Check that the API is running, then try again."
          action={
            <Button
              onClick={() => {
                setLoadError(null);
                load();
              }}
            >
              Retry
            </Button>
          }
        />
        <p className="mt-2 truncate text-center text-[11px] text-muted" title={loadError}>
          {loadError}
        </p>
      </div>
    );
  }

  if (!stats) {
    return <AnalyticsSkeleton />;
  }

  const by = stats.jobs_by_status;
  const { applied: applications } = funnelSteps(stats);
  const tiles: { key: string; label: string; value: number; hint?: string }[] = [
    {
      key: "total",
      label: "Roles tracked",
      value: stats.total_jobs,
      hint: `${stats.companies_total.toLocaleString()} companies`,
    },
    {
      key: "scouted",
      label: "Found by Scout",
      value: scoutJobs,
      hint: stats.total_jobs ? `${percent(scoutJobs, stats.total_jobs)} of roles` : undefined,
    },
    {
      key: "applied",
      label: "Applied",
      value: by.applied ?? 0,
      hint: applications ? `${applications.toLocaleString()} applications in all` : undefined,
    },
    { key: "interviews", label: "Interviews", value: by.interviewing ?? 0 },
    { key: "offers", label: "Offers", value: by.offer ?? 0 },
    {
      key: "rejected",
      label: "Rejected",
      value: by.rejected ?? 0,
      hint: applications && by.rejected ? `${percent(by.rejected, applications)} of applications` : undefined,
    },
  ];

  return (
    <div className="page-fit mx-auto w-full max-w-[1400px] gap-2 overflow-y-auto">
      <PageHeader
        title="Analytics"
        subtitle="Track roles by stage and see which outreach gets replies."
        className="shrink-0"
      />

      <div className="grid shrink-0 grid-cols-3 gap-2 lg:grid-cols-6">
        {tiles.map((t) => (
          <StatTile key={t.key} label={t.label} value={t.value} hint={t.hint} />
        ))}
      </div>

      <div className="grid shrink-0 grid-cols-1 gap-2 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)_minmax(13rem,0.65fr)]">
        <FunnelCard stats={stats} />
        <StatusCard stats={stats} />
        <OutreachCard stats={stats} />
      </div>

      <SectionCard
        title="Pipeline board"
        description="Drag a role by its handle to change its stage. Stages match the Jobs page."
        tight
        className="flex min-h-[22rem] flex-1 flex-col overflow-hidden [&>div:first-child]:mb-2 [&>div:first-child]:shrink-0"
      >
        <PipelineKanban jobs={boardJobs} onJobsChange={setJobs} fillHeight />
      </SectionCard>
    </div>
  );
}
