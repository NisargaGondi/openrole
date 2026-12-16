import type { Job } from "@/lib/types";

/** Shared pipeline stages: Analytics board columns and Jobs list filters (sentence-case labels). */
export const KANBAN_COLUMNS = [
  {
    id: "discovered",
    label: "Discovered",
    hint: "Found, not prepared yet",
    color: "#0b7ea8",
  },
  {
    id: "pipeline_complete",
    label: "Ready to apply",
    hint: "Tailored resume and drafted answers are ready",
    color: "#6366f1",
  },
  {
    id: "applied",
    label: "Applied",
    hint: "Application sent",
    color: "#3b82f6",
  },
  {
    id: "networks_reached",
    label: "Reached out",
    hint: "You messaged someone there",
    color: "#8b5cf6",
  },
  {
    id: "assessment",
    label: "Assessment",
    hint: "Take-home or online test",
    color: "#06b6d4",
  },
  {
    id: "interview",
    label: "Interview",
    hint: "Interviews in progress",
    color: "#f97316",
  },
  {
    id: "rejected",
    label: "Rejected",
    hint: "Not moving forward",
    color: "#ef4444",
  },
  {
    id: "job_offered",
    label: "Offer",
    hint: "Offer in hand",
    color: "#22c55e",
  },
  {
    id: "archived",
    label: "Archived",
    hint: "Parked for later, not deleted",
    color: "#94a3b8",
  },
] as const;

export type KanbanColumnId = (typeof KANBAN_COLUMNS)[number]["id"];

export const KANBAN_COLUMN_IDS = new Set<string>(KANBAN_COLUMNS.map((c) => c.id));

/** Jobs tab pipeline filter and row dropdown: same labels as Analytics. */
export const JOB_PIPELINE_FILTERS = KANBAN_COLUMNS.map((c) => ({
  value: c.id,
  label: c.label,
}));

/** Tailwind classes for pipeline stage badges (Jobs row select). */
export const PIPELINE_STAGE_STYLES: Record<KanbanColumnId, string> = {
  discovered:
    "border-sky-300 bg-sky-50 text-sky-800 dark:border-sky-500/40 dark:bg-sky-950/40 dark:text-sky-200",
  pipeline_complete:
    "border-violet-300 bg-violet-50 text-violet-800 dark:border-violet-500/40 dark:bg-violet-950/40 dark:text-violet-200",
  applied:
    "border-sky-400 bg-sky-50 text-sky-800 dark:border-sky-500/40 dark:bg-sky-950/40 dark:text-sky-200",
  networks_reached:
    "border-indigo-300 bg-indigo-50 text-indigo-800 dark:border-indigo-500/40 dark:bg-indigo-950/40 dark:text-indigo-200",
  assessment:
    "border-cyan-300 bg-cyan-50 text-cyan-900 dark:border-cyan-500/40 dark:bg-cyan-950/40 dark:text-cyan-200",
  interview:
    "border-orange-300 bg-orange-50 text-orange-900 dark:border-orange-500/40 dark:bg-orange-950/40 dark:text-orange-200",
  rejected:
    "border-red-300 bg-red-50 text-red-700 dark:border-red-500/40 dark:bg-red-950/40 dark:text-red-200",
  job_offered:
    "border-emerald-400 bg-emerald-50 text-emerald-800 dark:border-emerald-500/40 dark:bg-emerald-950/40 dark:text-emerald-200",
  archived:
    "border-slate-300 bg-slate-100 text-slate-600 dark:border-slate-500/40 dark:bg-slate-900/50 dark:text-slate-300",
};

export const KANBAN_PREVIEW_LIMIT = 5;

function inferKanbanColumn(job: Job): KanbanColumnId {
  const status = job.status;
  if (status === "archived") return "archived";
  if (status === "offer") return "job_offered";
  if (status === "rejected") return "rejected";
  if (status === "interviewing" || status === "waitlist") return "interview";
  if (status === "assessment") return "assessment";
  if (status === "applied") return "applied";
  if (job.outreach_sent || (job.sent_email_count ?? 0) > 0) {
    if (status === "discovered" || status === "reviewing") {
      return "networks_reached";
    }
  }
  if (status === "reviewing") return "pipeline_complete";
  if (status === "discovered") return "discovered";
  return "discovered";
}

export function jobKanbanColumn(job: Job): KanbanColumnId {
  const col = job.kanban_column;
  const status = job.status;

  // Archived always wins — parked roles should not appear under their old stage.
  if (status === "archived" || col === "archived") {
    return "archived";
  }

  if (col && KANBAN_COLUMN_IDS.has(col)) {
    // Legacy: applied roles stamped as pipeline_complete.
    if (status === "applied" && col === "pipeline_complete") {
      return "applied";
    }
    // Legacy: early-stage roles stamped as pipeline_complete.
    if (
      (status === "discovered" || status === "reviewing") &&
      col === "pipeline_complete" &&
      !(job.outreach_sent || (job.sent_email_count ?? 0) > 0)
    ) {
      return status === "reviewing" ? "pipeline_complete" : "discovered";
    }
    return col as KanbanColumnId;
  }
  return inferKanbanColumn(job);
}

export function groupJobsByKanbanColumn(jobs: Job[]): Record<KanbanColumnId, Job[]> {
  const groups = Object.fromEntries(KANBAN_COLUMNS.map((c) => [c.id, [] as Job[]])) as Record<
    KanbanColumnId,
    Job[]
  >;
  for (const job of jobs) {
    groups[jobKanbanColumn(job)].push(job);
  }
  for (const col of KANBAN_COLUMNS) {
    groups[col.id].sort(
      (a, b) => Date.parse(b.created_at ?? "") - Date.parse(a.created_at ?? ""),
    );
  }
  return groups;
}

export function normalizePipelineFilter(value: string): string {
  if (KANBAN_COLUMN_IDS.has(value) || value === "all") return value;
  const legacy: Record<string, string> = {
    outreach_sent: "networks_reached",
    reviewing: "pipeline_complete",
    interviewing: "interview",
    waitlist: "interview",
    offer: "job_offered",
  };
  return legacy[value] ?? value;
}

export function filterJobsByKanbanQuery(jobs: Job[], query: string): Job[] {
  const q = query.trim().toLowerCase();
  if (!q) return jobs;
  return jobs.filter((j) => {
    const hay = `${j.title} ${j.company} ${(j.locations ?? []).join(" ")}`.toLowerCase();
    return hay.includes(q);
  });
}
