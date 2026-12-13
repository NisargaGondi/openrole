import type { Job } from "@/lib/types";
import { jobKanbanColumn, KANBAN_COLUMN_IDS } from "./kanban";

export type JobSortKey = "newest" | "shortlist" | "company_tier" | "eval_score";

export type JobListControls = {
  query: string;
  /** Pipeline stages to show; empty = every stage. */
  statuses: string[];
  sort: JobSortKey;
  /** Only roles mentioning / targeting these graduation years */
  gradYears: number[];
  /** Only new-grad-friendly roles */
  newGradOnly: boolean;
  /** Minimum relevance score (scout/resume) */
  minRelevance: number | null;
  /** Only roles with a known posted date within 30 days. Unknown dates are excluded. */
  freshOnly: boolean;
  /** Only Forbes 30 Under 30 and other startups on the scout target list. */
  startupsOnly: boolean;
  /** Only roles Qualify scored at least this high. */
  minEval: number | null;
  /** Hide roles where Qualify found a dealbreaker. */
  noDealbreakers: boolean;
};

export const FRESH_MAX_AGE_DAYS = 30;

export const JOB_SORT_OPTIONS: { value: JobSortKey; label: string }[] = [
  { value: "eval_score", label: "Qualify score" },
  { value: "newest", label: "Recently scouted" },
  { value: "shortlist", label: "Shortlist first" },
  { value: "company_tier", label: "Company tier" },
];

const SHORTLIST_ORDER = { shortlist: 0, needs_evidence: 1, stretch: 2, ineligible: 3 };

function rank(job: Job) {
  return job.rank ?? {};
}

export function evalScore(job: Job): number | null {
  const raw = job.evaluation?.score ?? job.evaluation?.machine_summary?.score;
  if (raw == null) return null;
  const n = Number(raw);
  return Number.isFinite(n) ? n : null;
}

/** Qualify found a dealbreaker (PhD required, 3+ years, citizenship…). */
export function evalDealbreakers(job: Job): string[] {
  const ev = job.evaluation;
  const top = ev?.hard_stops ?? [];
  return top.length ? top : (ev?.machine_summary?.hard_stops ?? []);
}

function ts(iso: string | null | undefined): number {
  if (!iso) return 0;
  const n = Date.parse(iso);
  return Number.isFinite(n) ? n : 0;
}

export function filterAndSortJobs(jobs: Job[], controls: JobListControls): Job[] {
  const q = controls.query.trim().toLowerCase();
  let rows = jobs;

  if (controls.statuses.length) {
    const wanted = new Set(controls.statuses);
    rows = rows.filter((j) =>
      wanted.has(jobKanbanColumn(j)) || (!KANBAN_COLUMN_IDS.has(j.status) && wanted.has(j.status)),
    );
  }

  if (controls.minEval != null) {
    rows = rows.filter((j) => (evalScore(j) ?? -1) >= controls.minEval!);
  }

  if (controls.noDealbreakers) {
    rows = rows.filter((j) => !evalDealbreakers(j).length);
  }

  if (controls.newGradOnly) {
    rows = rows.filter((j) => rank(j).new_grad_friendly);
  }

  if (controls.gradYears.length) {
    rows = rows.filter((j) => {
      const years = rank(j).grad_years ?? [];
      if (!years.length && rank(j).new_grad_friendly) {
        // Soft match: new-grad roles without explicit year still pass when filtering 2026/2027
        return controls.gradYears.some((y) => y === 2026 || y === 2027);
      }
      return years.some((y) => controls.gradYears.includes(y));
    });
  }

  if (controls.minRelevance != null) {
    rows = rows.filter((j) => (rank(j).relevance ?? j.scout_score ?? j.resume_score ?? 0) >= controls.minRelevance!);
  }

  if (controls.freshOnly) {
    rows = rows.filter((j) => isFreshEnough(j));
  }

  if (controls.startupsOnly) {
    rows = rows.filter((j) => rank(j).startup_target);
  }

  if (q) {
    rows = rows.filter((j) => {
      const hay = `${j.title} ${j.company} ${(j.locations ?? []).join(" ")} ${(j.description ?? "").slice(0, 2000)} ${rank(j).comp_label ?? ""}`.toLowerCase();
      return hay.includes(q);
    });
  }

  const sorted = [...rows];
  sorted.sort((a, b) => {
    const ra = rank(a);
    const rb = rank(b);
    switch (controls.sort) {
      case "shortlist": {
        const priority = SHORTLIST_ORDER[a.shortlist_status ?? "needs_evidence"]
          - SHORTLIST_ORDER[b.shortlist_status ?? "needs_evidence"];
        return priority || (b.scout_score ?? -1) - (a.scout_score ?? -1) || ts(b.created_at) - ts(a.created_at);
      }
      case "eval_score": {
        const sa = evalScore(a);
        const sb = evalScore(b);
        if (sa == null && sb == null) return ts(b.created_at) - ts(a.created_at);
        if (sa == null) return 1;
        if (sb == null) return -1;
        // A dealbreaker sinks a role below every role without one, whatever its score.
        const da = evalDealbreakers(a).length ? 1 : 0;
        const db = evalDealbreakers(b).length ? 1 : 0;
        return da - db || sb - sa || ts(b.created_at) - ts(a.created_at);
      }
      case "company_tier":
        return (rb.company_tier ?? 0) - (ra.company_tier ?? 0);
      case "newest":
      default:
        return ts(b.created_at) - ts(a.created_at);
    }
  });

  return sorted;
}

function isFreshEnough(job: Job): boolean {
  const info = rank(job);
  if (info.date_unknown || job.posted_at == null || info.age_days == null) return false;
  return info.age_days <= FRESH_MAX_AGE_DAYS;
}
