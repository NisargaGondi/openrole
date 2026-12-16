"use client";

import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
} from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Ban, Briefcase, ExternalLink, Radar, Search, SearchX, Trash2, X, Zap } from "lucide-react";
import { ActivityFeed } from "@/components/signal/ActivityFeed";
import { CompanyLogo } from "@/components/signal/CompanyLogo";
import { JobArtifactPane } from "@/components/signal/JobArtifactPane";
import { RolePipelineBar } from "@/components/signal/RolePipelineBar";
import { VisaTags } from "@/components/signal/VisaTags";
import { SplitGroup, SplitHandle, SplitPanel } from "@/components/signal/SplitLayout";
import { Badge, Button, EmptyState, IconButton, Skeleton } from "@/components/signal/ui";
import { api } from "@/lib/api";
import { FilterChip, FilterMenu, Select, type FilterOption } from "@/components/signal/FilterControls";
import {
  DEFAULT_JOB_ARTIFACT,
  applicationProgress,
  normalizeArtifactKey,
  type JobArtifactKey,
} from "@/lib/jobArtifacts";
import {
  evalDealbreakers,
  evalScore,
  filterAndSortJobs,
  JOB_SORT_OPTIONS,
  type JobSortKey,
} from "@/lib/jobSort";
import {
  jobKanbanColumn,
  KANBAN_COLUMNS,
  normalizePipelineFilter,
  type KanbanColumnId,
} from "@/lib/kanban";
import { prefetchResumeOptions } from "@/lib/resumeOptions";
import { saveSession } from "@/lib/session";
import {
  loadJobsFilterPrefs,
  loadLiveUpdatePrefs,
  saveJobsFilterPrefs,
  saveLiveUpdatePrefs,
  type JobsFilterPrefs,
} from "@/lib/uiPrefs";
import { useVisibleInterval } from "@/lib/useVisibleInterval";
import { useNarrow } from "@/lib/useNarrow";
import type { ActivityLine, Job, JobDetail } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Rows rendered up front, and added each time the list is scrolled near its end. */
const PAGE_SIZE = 60;

/** Link styled like <Button variant="secondary" size="sm"> (Button renders a <button>). */
const LINK_BUTTON_SM =
  "inline-flex h-7 shrink-0 items-center justify-center gap-1 whitespace-nowrap rounded-lg border border-slate-200/80 bg-white/60 px-2.5 text-[11px] font-semibold text-slate-700 outline-none transition hover:border-slate-300 hover:bg-white/90 hover:text-slate-900 dark:hover:text-white focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:border-white/10 dark:bg-white/[0.04] dark:text-slate-200 dark:hover:border-white/20 dark:hover:bg-white/[0.08]";

/** Link styled like <IconButton> (IconButton renders a <button>). */
const ICON_LINK =
  "inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-slate-400 outline-none transition hover:bg-slate-100/80 hover:text-slate-700 focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:hover:bg-white/[0.06] dark:hover:text-slate-200";

function sentenceCase(label: string): string {
  return label.charAt(0).toUpperCase() + label.slice(1).toLowerCase();
}

const STAGE_OPTIONS: FilterOption[] = KANBAN_COLUMNS.map(({ id, label, color }) => ({
  value: id,
  label: sentenceCase(label),
  color,
}));

const BLOCKED_APPLY_HOSTS = /linkedin\.com|indeed\.com|joinhandshake\.com/i;

/** Employer posting first; job boards only when nothing else is known. */
function postingHref(j: Job): string | null {
  return (
    [j.ats?.apply_url, j.apply_url, j.source_url].find((u) => u && !BLOCKED_APPLY_HOSTS.test(u)) ||
    j.apply_url ||
    j.ats?.apply_url ||
    j.source_url ||
    null
  );
}

function parseDate(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

function fullDate(d: Date): string {
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

function shortDate(d: Date): string {
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleDateString(undefined, sameYear ? { month: "short", day: "numeric" } : {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

function ageLabel(days: number): string {
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 14) return `${days} days ago`;
  if (days < 60) return `${Math.floor(days / 7)} weeks ago`;
  if (days < 365) return `${Math.floor(days / 30)} months ago`;
  const years = Math.floor(days / 365);
  return years === 1 ? "a year ago" : `${years} years ago`;
}

function postedLabel(job: Job): string {
  const days = job.rank?.age_days;
  if (job.rank?.date_unknown || job.posted_at == null || days == null) return "Post date unknown";
  return `Posted ${ageLabel(days)}`;
}

function scoutedLabel(iso: string | null | undefined): string | null {
  const d = parseDate(iso);
  if (!d) return null;
  const today = new Date();
  const startOfDay = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((startOfDay(today) - startOfDay(d)) / 86_400_000);
  if (diff === 0) return "Scouted today";
  if (diff === 1) return "Scouted yesterday";
  return `Scouted ${shortDate(d)}`;
}

function rowMetaTitle(job: Job): string {
  const posted = parseDate(job.posted_at);
  const scouted = parseDate(job.created_at);
  return [
    job.company,
    posted ? `Posted ${fullDate(posted)}` : "Post date unknown",
    scouted ? `Scouted ${fullDate(scouted)}` : null,
    job.locations?.length ? job.locations.join("; ") : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

/** Qualify score (0–5) as a quiet tag; a dealbreaker turns it rose with a stop icon. */
function EvalScore({ job }: { job: Job }) {
  const n = evalScore(job);
  if (n == null) return null;
  const stops = evalDealbreakers(job);
  const decision = job.evaluation?.machine_summary?.final_decision;
  const tone = stops.length ? "danger" : n >= 4 ? "success" : n >= 3.5 ? "warn" : "neutral";
  return (
    <Badge
      tone={tone}
      icon={stops.length ? <Ban className="h-3 w-3" aria-hidden /> : undefined}
      title={
        stops.length
          ? `Qualify score ${n.toFixed(1)} of 5. Dealbreaker: ${stops[0]}`
          : `Qualify score ${n.toFixed(1)} of 5${decision ? `. ${decision}` : ""}`
      }
      className="tabular-nums"
    >
      {n.toFixed(1)}
      {stops.length ? <span className="sr-only">, dealbreaker</span> : null}
    </Badge>
  );
}

const ATTENTION: Record<NonNullable<Job["attention"]>, { label: string; tone: "warn" | "danger"; title: string }> = {
  submit_unconfirmed: {
    label: "Check submit",
    tone: "warn",
    title: "Submit was clicked but the employer never confirmed. Check your email, then settle it on the role.",
  },
  prep_failed: {
    label: "Prep failed",
    tone: "danger",
    title: "The application form could not be prepared. Open the role to see why.",
  },
  paused: { label: "Paused", tone: "warn", title: "The pipeline stopped before it finished. Run it again to continue." },
};

/** Something about this role needs the user (from the list endpoint). */
function AttentionBadge({ job }: { job: Job }) {
  const a = job.attention ? ATTENTION[job.attention] : null;
  if (!a) return null;
  return (
    <Badge tone={a.tone} title={a.title} className="shrink-0">
      {a.label}
    </Badge>
  );
}

type JobRowProps = {
  job: Job;
  active: boolean;
  confirmDelete: boolean;
  onSelect: (id: string) => void;
  onStageChange: (job: Job, column: KanbanColumnId) => void;
  onAskDelete: (id: string | null) => void;
  onDelete: (job: Job) => void;
};

const JobRow = memo(function JobRow({
  job,
  active,
  confirmDelete,
  onSelect,
  onStageChange,
  onAskDelete,
  onDelete,
}: JobRowProps) {
  const href = postingHref(job);
  const scouted = scoutedLabel(job.created_at);
  const stopRow = {
    onClick: (e: ReactMouseEvent) => e.stopPropagation(),
    onKeyDown: (e: ReactKeyboardEvent) => e.stopPropagation(),
  };

  return (
    <div
      data-job-id={job.id}
      onClick={() => onSelect(job.id)}
      className={cn(
        "group relative cursor-pointer rounded-xl px-3 py-2.5 transition-colors",
        active
          ? "bg-sky-500/[0.08] ring-1 ring-inset ring-sky-500/25 dark:bg-sky-400/[0.08] dark:ring-sky-400/25"
          : "hover:bg-slate-500/[0.06] dark:hover:bg-white/[0.04]",
      )}
    >
      <div className="flex gap-2.5">
        <CompanyLogo domain={job.company_domain} company={job.company} size={32} className="mt-0.5" />
        <div className="@container min-w-0 flex-1">
          {/* Real button so the row is reachable by keyboard; its click bubbles to the row. */}
          <button
            type="button"
            title={job.title}
            aria-current={active ? "true" : undefined}
            className="block w-full rounded text-left [overflow-wrap:anywhere] text-sm font-semibold text-heading outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40"
          >
            {job.title}
          </button>
          {job.locations?.length ? <p className="mt-0.5 text-xs text-body [overflow-wrap:anywhere]">{job.locations.join(" · ")}</p> : null}
          <p className="mt-0.5 text-xs text-muted" title={rowMetaTitle(job)}>
            {job.company ? <span className="font-medium text-body">{job.company}</span> : null}
            {job.company ? " · " : null}
            {postedLabel(job)}
            {scouted ? ` · ${scouted}` : null}
            {job.application_review && job.status === "applied" ? (
              <span title={job.application_review.reason}>
                {" · "}{job.application_review.label}
                {job.application_review.days !== null && (
                  job.application_review.days === 0 ? " · Applied today"
                    : " · Applied " + job.application_review.days + (job.application_review.days === 1 ? " day ago" : " days ago")
                )}
              </span>
            ) : null}
            {applicationProgress(job) === "reach_out" ? (
              <span className="font-medium text-sky-700 dark:text-sky-300"> · Reach out next</span>
            ) : applicationProgress(job) === "complete" ? (
              <span className="font-medium text-emerald-700 dark:text-emerald-300"> · Outreach recorded</span>
            ) : null}
          </p>
          <div className="mt-1.5 flex min-h-7 items-center gap-1.5">
            <div {...stopRow} className="shrink-0">
              <Select
                label={`Pipeline stage for ${job.title}`}
                variant="pill"
                size="sm"
                value={jobKanbanColumn(job)}
                options={STAGE_OPTIONS}
                className="max-w-[10rem]"
                onChange={(value) => onStageChange(job, value as KanbanColumnId)}
              />
            </div>
            <span className="shrink-0">
              <EvalScore job={job} />
            </span>
            <AttentionBadge job={job} />
            <VisaTags visa={job.visa} size="sm" limit={2} className="hidden min-w-0 flex-nowrap overflow-hidden @[19rem]:flex" />
            <div
              data-job-row-actions
              {...stopRow}
              className={cn(
                "ml-auto flex shrink-0 items-center transition-opacity",
                active || confirmDelete
                  ? "opacity-100"
                  : "opacity-0 group-focus-within:opacity-100 group-hover:opacity-100",
              )}
            >
              <Link
                href={`/?job=${job.id}&step=qualify`}
                title="Open in Signal"
                aria-label="Open in Signal"
                onClick={() => saveSession({ jobId: job.id, step: "qualify" })}
                className={ICON_LINK}
              >
                <Zap className="h-3.5 w-3.5" />
              </Link>
              {href ? (
                <a
                  href={href}
                  target="_blank"
                  rel="noreferrer"
                  title="Open the posting"
                  aria-label="Open the posting"
                  className={ICON_LINK}
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                </a>
              ) : null}
              <IconButton
                label="Delete role"
                tone="danger"
                icon={<Trash2 className="h-3.5 w-3.5" />}
                aria-expanded={confirmDelete}
                onClick={() => onAskDelete(confirmDelete ? null : job.id)}
              />
            </div>
          </div>
          {confirmDelete ? (
            <div
              data-job-row-actions
              {...stopRow}
              role="alertdialog"
              aria-label="Delete this role?"
              className="mt-2 flex flex-wrap items-center gap-2 rounded-xl bg-rose-500/[0.07] px-3 py-2 ring-1 ring-inset ring-rose-500/20"
            >
              <p className="min-w-0 flex-1 text-xs text-body">
                <span className="font-semibold text-heading">Delete this role?</span> Its drafts go too.
                This can&apos;t be undone.
              </p>
              <div className="flex shrink-0 gap-1.5">
                <Button size="sm" variant="ghost" onClick={() => onAskDelete(null)}>
                  Cancel
                </Button>
                <Button size="sm" variant="danger" onClick={() => onDelete(job)}>
                  Delete
                </Button>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
});

function RowSkeleton() {
  return (
    <div className="flex gap-2.5 px-3 py-2.5" aria-hidden>
      <Skeleton className="h-8 w-8 shrink-0 rounded-lg" />
      <div className="min-w-0 flex-1 space-y-2">
        <Skeleton className="h-3.5 w-3/4" />
        <Skeleton className="h-3 w-1/2" />
        <div className="flex gap-1.5 pt-0.5">
          <Skeleton className="h-6 w-24 rounded-full" />
          <Skeleton className="h-5 w-10 rounded-full" />
          <Skeleton className="h-5 w-16 rounded-full" />
        </div>
      </div>
    </div>
  );
}

function DetailSkeleton() {
  return (
    <div className="flex h-full min-h-0 flex-col gap-2" aria-busy aria-label="Loading role">
      <div className="glass flex shrink-0 items-center gap-3 rounded-2xl px-3 py-2.5">
        <Skeleton className="h-8 w-8 rounded-lg" />
        <div className="flex-1 space-y-1.5">
          <Skeleton className="h-3 w-20" />
          <Skeleton className="h-3.5 w-48" />
        </div>
        <Skeleton className="h-7 w-24 rounded-lg" />
      </div>
      <div className="glass min-h-0 flex-1 rounded-2xl">
        <div className="flex items-start gap-3 border-b glass-divider px-4 py-3">
          <Skeleton className="h-9 w-9 rounded-xl" />
          <div className="flex-1 space-y-2">
            <Skeleton className="h-3 w-24" />
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-3 w-40" />
          </div>
        </div>
        <div className="space-y-2.5 p-4">
          <Skeleton className="h-8 w-56 rounded-lg" />
          {["w-full", "w-11/12", "w-full", "w-4/5", "w-full", "w-3/4", "w-10/12", "w-2/3"].map((w, i) => (
            <Skeleton key={i} className={cn("h-3", w)} />
          ))}
        </div>
      </div>
    </div>
  );
}

export function JobsWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const narrow = useNarrow();
  const [mobileView, setMobileView] = useState<"Roles" | "Details" | "Activity">(() =>
    searchParams.has("job") || searchParams.has("view") ? "Details" : "Roles",
  );

  const [jobs, setJobs] = useState<Job[]>([]);
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [artifact, setArtifact] = useState<JobArtifactKey>(() => normalizeArtifactKey(searchParams.get("view")));
  const detailRequest = useRef(0);
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [activity, setActivity] = useState<ActivityLine[]>([]);
  const [localLogs, setLocalLogs] = useState<
    { message: string; company?: string | null; role?: string | null; job_id?: string | null }[]
  >([]);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [prefs] = useState(loadJobsFilterPrefs);
  const [query, setQuery] = useState(() => prefs.query);
  // ?stage=pipeline_complete (from Today, notifications) wins over the saved filter.
  const [statusFilters, setStatusFilters] = useState<string[]>(() => {
    const fromUrl = searchParams.get("stage");
    return fromUrl ? [normalizePipelineFilter(fromUrl)] : prefs.statusFilters.map(normalizePipelineFilter);
  });
  const [sort, setSort] = useState<JobSortKey>(() => prefs.sort);
  const [freshOnly, setFreshOnly] = useState(() => prefs.freshOnly);
  const [startupsOnly, setStartupsOnly] = useState(() => prefs.startupsOnly);
  const [grad2026, setGrad2026] = useState(() => prefs.grad2026);
  const [grad2027, setGrad2027] = useState(() => prefs.grad2027);
  const [newGradOnly, setNewGradOnly] = useState(() => prefs.newGradOnly);
  const [strongOnly, setStrongOnly] = useState(() => prefs.strongOnly);
  const [noDealbreakers, setNoDealbreakers] = useState(() => prefs.noDealbreakers);
  const [pollActivity, setPollActivity] = useState(() => loadLiveUpdatePrefs().pollActivity);
  /** When set, show inline delete confirm for this job id. */
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const sentinelRef = useRef<HTMLDivElement>(null);

  const fromUrlJob = searchParams.get("job");
  const fromUrlView = searchParams.get("view");
  // Read inside loadJobs without making it change (and every row re-render) on each URL sync.
  const urlJobRef = useRef(fromUrlJob);
  useEffect(() => {
    urlJobRef.current = fromUrlJob;
  }, [fromUrlJob]);

  const persist = useCallback(
    (jobId: string | null, view: JobArtifactKey) => {
      const q = new URLSearchParams();
      if (jobId) q.set("job", jobId);
      q.set("view", normalizeArtifactKey(view));
      const next = `/jobs?${q.toString()}`;
      if (typeof window !== "undefined") {
        const cur = `${window.location.pathname}${window.location.search}`;
        if (cur === next) return;
      }
      router.replace(next, { scroll: false });
    },
    [router],
  );

  const pushLog = useCallback((message: string, job?: Pick<Job, "id" | "company" | "title"> | null) => {
    setLocalLogs((prev) => [
      ...prev.slice(-20),
      { message, company: job?.company ?? null, role: job?.title ?? null, job_id: job?.id ?? null },
    ]);
  }, []);

  const loadJobs = useCallback(async () => {
    await api.jobs().then(({ jobs: list }) => {
      const urlJob = urlJobRef.current;
      setJobs(list);
      setListError(null);
      // Keep an explicit ?job= or the current role. Otherwise leave it empty: the first
      // row of the filtered, sorted list is picked below (the API order is not the list order).
      setSelectedId((current) => {
        const preferred = urlJob ?? current;
        if (preferred && list.some((j) => j.id === preferred)) return preferred;
        if (current && list.some((j) => j.id === current)) return current;
        return null;
      });
      if (urlJob && !list.some((j) => j.id === urlJob)) {
        saveSession({ jobId: null });
      }
    }, (e) => {
      setListError(e instanceof Error ? e.message : String(e));
    }).finally(() => setLoading(false));
  }, []);

  const loadDetail = useCallback(async (id: string) => {
    const request = ++detailRequest.current;
    await api.job(id).then((d) => {
      if (request !== detailRequest.current) return;
      setDetailError(null);
      setDetail(d);
    }, (e) => {
      if (request !== detailRequest.current) return;
      const msg = e instanceof Error ? e.message : String(e);
      setDetail(null);
      // Stale ?job= after wipe / delete — clear selection instead of crashing the page.
      if (/job not found/i.test(msg)) {
        setJobs((list) => list.filter((j) => j.id !== id));
        setSelectedId((cur) => (cur === id ? null : cur));
        saveSession({ jobId: null });
        setDetailError(null);
        return;
      }
      setDetailError(msg || "Failed to load role details");
      console.warn("loadDetail failed:", msg);
    }).finally(() => {
      if (request === detailRequest.current) setDetailLoading(false);
    });
  }, []);

  const refreshActivity = useCallback(async () => {
    await api.activity().then(({ lines }) => setActivity(lines), () => {
      /* Preserve the last activity feed while offline. */
    });
  }, []);

  // Mount once — do not re-fetch the full list when URL job/view params sync.
  useEffect(() => {
    void loadJobs();
    void refreshActivity();
    void prefetchResumeOptions();
  }, [loadJobs, refreshActivity]);

  useEffect(() => {
    const prefs: JobsFilterPrefs = {
      query,
      statusFilters,
      sort,
      freshOnly,
      startupsOnly,
      grad2026,
      grad2027,
      newGradOnly,
      strongOnly,
      noDealbreakers,
    };
    saveJobsFilterPrefs(prefs);
  }, [
    query,
    statusFilters,
    sort,
    freshOnly,
    startupsOnly,
    grad2026,
    grad2027,
    newGradOnly,
    strongOnly,
    noDealbreakers,
  ]);

  useVisibleInterval(refreshActivity, 8000, pollActivity);

  const [lastRoute, setLastRoute] = useState({ job: fromUrlJob, view: fromUrlView });
  if (lastRoute.job !== fromUrlJob || lastRoute.view !== fromUrlView) {
    setLastRoute({ job: fromUrlJob, view: fromUrlView });
    setArtifact(normalizeArtifactKey(fromUrlView));
    if (fromUrlJob && jobs.some((j) => j.id === fromUrlJob)) setSelectedId(fromUrlJob);
  }

  const [detailFor, setDetailFor] = useState(selectedId);
  if (detailFor !== selectedId) {
    setDetailFor(selectedId);
    setDetail(null);
    setDetailError(null);
    setDetailLoading(Boolean(selectedId));
  }
  useEffect(() => {
    if (selectedId) void loadDetail(selectedId);
    return () => {
      detailRequest.current += 1;
    };
  }, [selectedId, loadDetail]);

  useEffect(() => {
    if (loading) return;
    persist(selectedId, artifact);
  }, [selectedId, artifact, persist, loading]);

  useEffect(() => {
    if (!pendingDeleteId) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPendingDeleteId(null);
    };
    const onPointer = (e: MouseEvent) => {
      const t = e.target;
      if (t instanceof Element && t.closest("[data-job-row-actions]")) return;
      setPendingDeleteId(null);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onPointer);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onPointer);
    };
  }, [pendingDeleteId]);

  const gradYears = useMemo(() => {
    const ys: number[] = [];
    if (grad2026) ys.push(2026);
    if (grad2027) ys.push(2027);
    return ys;
  }, [grad2026, grad2027]);

  const [reviewFilters, setReviewFilters] = useState<string[]>([]);
  const filtered = useMemo(
    () =>
      filterAndSortJobs(reviewFilters.length
        ? jobs.filter((job) => job.application_review && reviewFilters.includes(job.application_review.state))
        : jobs, {
        query,
        statuses: statusFilters,
        sort,
        gradYears,
        newGradOnly,
        minRelevance: null,
        freshOnly,
        startupsOnly,
        minEval: strongOnly ? 4 : null,
        noDealbreakers,
      }),
    [
      jobs,
      reviewFilters,
      query,
      statusFilters,
      sort,
      gradYears,
      newGradOnly,
      freshOnly,
      startupsOnly,
      strongOnly,
      noDealbreakers,
    ],
  );

  // No explicit role: open the first row the user actually sees (filtered + sorted).
  // A role that a filter later hides stays open; nothing re-selects until it is cleared.
  // (Adjusting state while rendering, as React recommends over an effect.)
  if (!loading && !selectedId && filtered.length) {
    setSelectedId(filtered[0].id);
  }

  // New filters, sort or search: start again at the top with the first page.
  const listKey = [
    query.trim(),
    statusFilters.join(","),
    reviewFilters.join(","),
    sort,
    freshOnly,
    startupsOnly,
    grad2026,
    grad2027,
    newGradOnly,
    strongOnly,
    noDealbreakers,
  ].join("|");
  const [renderedKey, setRenderedKey] = useState(listKey);
  if (renderedKey !== listKey) {
    setRenderedKey(listKey);
    setVisibleCount(PAGE_SIZE);
  }
  useEffect(() => {
    listRef.current?.scrollTo({ top: 0 });
  }, [listKey]);

  // Always render far enough to include the open role, so it can be scrolled to.
  const selectedIndex = selectedId ? filtered.findIndex((j) => j.id === selectedId) : -1;
  const renderCount = Math.min(filtered.length, Math.max(visibleCount, selectedIndex + 1 + 10));
  const hasMore = renderCount < filtered.length;

  // Render more rows as the end of the list comes near. Re-observing after each page
  // makes the observer report again if the sentinel is still on screen.
  useEffect(() => {
    const root = listRef.current;
    const el = sentinelRef.current;
    if (!hasMore || !root || !el) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setVisibleCount((c) => Math.max(c, renderCount) + PAGE_SIZE);
        }
      },
      { root, rootMargin: "0px 0px 600px 0px" },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [hasMore, renderCount]);

  // Bring the open role into view when it is chosen from the URL or picked automatically.
  useEffect(() => {
    if (loading || !selectedId) return;
    const raf = requestAnimationFrame(() => {
      listRef.current
        ?.querySelector<HTMLElement>(`[data-job-id="${CSS.escape(selectedId)}"]`)
        ?.scrollIntoView({ block: "nearest" });
    });
    return () => cancelAnimationFrame(raf);
  }, [selectedId, loading]);

  const stageOptions = useMemo(() => {
    const counts = new Map<string, number>();
    for (const j of jobs) {
      const col = jobKanbanColumn(j);
      counts.set(col, (counts.get(col) ?? 0) + 1);
    }
    return STAGE_OPTIONS.map((o) => ({ ...o, count: counts.get(o.value) ?? 0 }));
  }, [jobs]);

  const filtersActive =
    reviewFilters.length > 0 ||
    statusFilters.length > 0 ||
    freshOnly ||
    startupsOnly ||
    grad2026 ||
    grad2027 ||
    newGradOnly ||
    strongOnly ||
    noDealbreakers;
  const narrowed = filtersActive || Boolean(query.trim());

  const clearFilters = () => {
    setReviewFilters([]);
    setStatusFilters([]);
    setFreshOnly(false);
    setStartupsOnly(false);
    setGrad2026(false);
    setGrad2027(false);
    setNewGradOnly(false);
    setStrongOnly(false);
    setNoDealbreakers(false);
  };

  const updatePipelineStage = useCallback(
    async (job: Job, column: KanbanColumnId) => {
      try {
        const res = await api.updateJobKanbanColumn(job.id, column);
        setDetail((d) => d?.job.id === job.id ? { ...d, job: { ...d.job, ...res.job } } : d);
        if (selectedId === job.id && column === "applied" && applicationProgress(res.job) === "reach_out") {
          setArtifact("people");
        }
        setJobs((prev) => prev.map((j) => (j.id === job.id ? { ...j, ...res.job } : j)));
      } catch (e) {
        pushLog(`Couldn't change the stage: ${e instanceof Error ? e.message : String(e)}`, job);
      }
    },
    [pushLog, selectedId],
  );

  const deleteRole = useCallback(
    async (job: Job) => {
      setPendingDeleteId(null);
      try {
        await api.deleteJob(job.id);
      } catch (e) {
        pushLog(`Couldn't delete the role: ${e instanceof Error ? e.message : String(e)}`, job);
        return;
      }
      setSelectedId((cur) => (cur === job.id ? null : cur));
      setDetail((d) => (d?.job.id === job.id ? null : d));
      await loadJobs();
    },
    [loadJobs, pushLog],
  );

  const selectJob = useCallback((id: string) => {
    setMobileView("Details");
    setSelectedId(id);
    const job = jobs.find((j) => j.id === id);
    const view = job && applicationProgress(job) === "reach_out" ? "people" : DEFAULT_JOB_ARTIFACT;
    setArtifact(view);
    saveSession({ jobId: id, step: view });
  }, [jobs]);

  const onLog = (msg: string) => {
    pushLog(msg, detail?.job ?? (selectedId ? { id: selectedId, company: null, title: "" } : null));
    void refreshActivity();
  };

  const displayActivity: ActivityLine[] = [
    ...activity,
    ...localLogs.map((entry, i) => ({
      id: 9100 + i,
      time: "",
      ago: "live",
      message: entry.message,
      level: "info",
      icon: "dot",
      company: entry.company,
      role: entry.role || null,
      job_id: entry.job_id,
    })),
  ];

  const countLabel = loading
    ? null
    : narrowed
      ? `${filtered.length.toLocaleString()} of ${jobs.length.toLocaleString()}`
      : jobs.length.toLocaleString();

  const roles = (
    <div className="glass flex h-full min-h-0 flex-col overflow-hidden rounded-2xl">
      <div className="flex shrink-0 items-center justify-between gap-2 border-b glass-divider px-3 py-2">
        <h3 className="flex min-w-0 items-baseline gap-1.5 text-sm font-semibold text-heading">
          Roles
          {countLabel ? (
            <span className="truncate text-xs font-normal tabular-nums text-muted">{countLabel}</span>
          ) : (
            <Skeleton className="h-3 w-10 self-center" />
          )}
        </h3>
        <div className="flex shrink-0 items-center gap-1">
          <Button
            variant="ghost"
            size="sm"
            aria-pressed={pollActivity}
            title={
              pollActivity
                ? "Live activity is on: the feed refreshes every few seconds"
                : "Refresh the activity feed every few seconds while this page is open"
            }
            onClick={() => {
              const next = !pollActivity;
              setPollActivity(next);
              saveLiveUpdatePrefs({ ...loadLiveUpdatePrefs(), pollActivity: next });
            }}
            icon={
              <span
                aria-hidden
                className={cn(
                  "h-1.5 w-1.5 rounded-full",
                  pollActivity ? "animate-pulse bg-emerald-500" : "bg-slate-400/70",
                )}
              />
            }
            className={cn(pollActivity && "text-emerald-700 dark:text-emerald-300")}
          >
            Live
          </Button>
          <Link href="/scout" className={LINK_BUTTON_SM} title="Find new roles or add a posting">
            <Radar className="h-3.5 w-3.5" aria-hidden /> Scout
          </Link>
        </div>
      </div>
      <div className="shrink-0 space-y-2 border-b glass-divider px-3 py-2.5">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search title, company, pay…"
            aria-label="Search roles"
            className="glass-input h-8 w-full rounded-lg pl-8 pr-9 text-sm"
          />
          {query ? (
            <IconButton
              label="Clear search"
              icon={<X className="h-3.5 w-3.5" />}
              onClick={() => setQuery("")}
              className="absolute right-0.5 top-1/2 -translate-y-1/2"
            />
          ) : null}
        </div>
        <div className="flex gap-2">
          <FilterMenu
            label="Stage"
            multiple
            emptyText="All"
            options={stageOptions}
            selected={statusFilters}
            onChange={setStatusFilters}
            className="flex-1"
          />
          <FilterMenu
            label="Sort"
            align="right"
            options={JOB_SORT_OPTIONS}
            selected={[sort]}
            onChange={(next) => next[0] && setSort(next[0] as JobSortKey)}
            className="flex-1"
          />
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <FilterMenu
            label="Application"
            emptyText="All"
            multiple
            options={[
              { value: "recent", label: "Recent" },
              { value: "follow_up", label: "Follow-up window" },
              { value: "dormant", label: "Dormant" },
              { value: "closed", label: "Role closed" },
              { value: "check_posting", label: "Check posting" },
              { value: "unknown", label: "Date unknown" },
              { value: "rejected", label: "Rejected" },
              { value: "active", label: "In progress" },
            ]}
            selected={reviewFilters}
            onChange={setReviewFilters}
          />
          <FilterChip
            active={strongOnly}
            onClick={() => setStrongOnly((v) => !v)}
            title="Qualify score 4.0 or higher"
          >
            Score 4.0+
          </FilterChip>
          <FilterChip
            active={noDealbreakers}
            onClick={() => setNoDealbreakers((v) => !v)}
            title="Hide roles where Qualify found a dealbreaker, such as a PhD, years of experience or clearance"
          >
            No dealbreakers
          </FilterChip>
          <FilterChip
            active={freshOnly}
            onClick={() => setFreshOnly((v) => !v)}
            title="Posted in the last 30 days. Roles without a post date are hidden."
          >
            Last 30 days
          </FilterChip>
          <FilterChip
            active={startupsOnly}
            onClick={() => setStartupsOnly((v) => !v)}
            title="Startups on your Scout target list"
          >
            Startups
          </FilterChip>
          <FilterChip active={newGradOnly} onClick={() => setNewGradOnly((v) => !v)}>
            New grad
          </FilterChip>
          <FilterChip active={grad2026} onClick={() => setGrad2026((v) => !v)} title="Mentions 2026 graduates">
            Class of 2026
          </FilterChip>
          <FilterChip active={grad2027} onClick={() => setGrad2027((v) => !v)} title="Mentions 2027 graduates">
            Class of 2027
          </FilterChip>
          {filtersActive ? (
            <Button variant="ghost" size="sm" onClick={clearFilters} className="ml-auto">
              Clear
            </Button>
          ) : null}
        </div>
      </div>
      <div
        ref={listRef}
        className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-1.5"
        aria-busy={loading || undefined}
      >
        {loading ? (
          Array.from({ length: 8 }, (_, i) => <RowSkeleton key={i} />)
        ) : listError && !jobs.length ? (
          <EmptyState
            icon={<SearchX className="h-4 w-4" />}
            title="Couldn't load roles"
            description={
              <span title={listError}>The OpenRole API didn&apos;t respond. Check that it is running.</span>
            }
            action={
              <Button
                onClick={() => {
                  setLoading(true);
                  void loadJobs();
                }}
              >
                Retry
              </Button>
            }
          />
        ) : !jobs.length ? (
          <EmptyState
            icon={<Briefcase className="h-4 w-4" />}
            title="No roles yet"
            description="Find new roles or add a job posting in Scout."
            action={
              <Link href="/scout" className={LINK_BUTTON_SM}>
                <Radar className="h-3.5 w-3.5" aria-hidden /> Open Scout
              </Link>
            }
          />
        ) : !filtered.length ? (
          <EmptyState
            icon={<SearchX className="h-4 w-4" />}
            title="No roles match"
            description={
              query.trim()
                ? `Nothing matches “${query.trim()}” with these filters.`
                : "Nothing matches these filters."
            }
            action={
              <Button
                onClick={() => {
                  clearFilters();
                  setQuery("");
                }}
              >
                Clear search and filters
              </Button>
            }
          />
        ) : (
          <div className="space-y-0.5">
            {filtered.slice(0, renderCount).map((j) => (
              <JobRow
                key={j.id}
                job={j}
                active={j.id === selectedId}
                confirmDelete={pendingDeleteId === j.id}
                onSelect={selectJob}
                onStageChange={updatePipelineStage}
                onAskDelete={setPendingDeleteId}
                onDelete={deleteRole}
              />
            ))}
            {hasMore ? (
              <div ref={sentinelRef}>
                <RowSkeleton />
                <RowSkeleton />
              </div>
            ) : null}
          </div>
        )}
      </div>
    </div>
  );

  const details = detail && selectedId === detail.job.id ? (
      <div className="flex h-full min-h-0 flex-col gap-2">
        <RolePipelineBar
          className="shrink-0"
          job={detail.job}
          pipeline={detail.pipeline}
          onLog={onLog}
          onRefresh={() => selectedId && loadDetail(selectedId).then(() => loadJobs())}
          onOpenView={(view) => setArtifact(normalizeArtifactKey(view))}
        />
        <div className="min-h-0 flex-1">
          <JobArtifactPane
            detail={detail}
            artifact={artifact}
            onArtifactChange={setArtifact}
            onRefresh={() => selectedId && loadDetail(selectedId).then(() => loadJobs())}
            onLog={onLog}
          />
        </div>
      </div>
    ) : loading || (selectedId && detailLoading) || (selectedId && !detailError && !detail) ? (
      <DetailSkeleton />
    ) : (
      <div className="glass flex h-full items-center justify-center rounded-2xl p-6">
        {!jobs.length ? (
          <EmptyState
            icon={<Briefcase className="h-4 w-4" />}
            title="Your saved roles show up here"
            description="Each role gets its description, Qualify report, people and drafts."
            action={
              <Link href="/scout" className={LINK_BUTTON_SM}>
                <Radar className="h-3.5 w-3.5" aria-hidden /> Open Scout
              </Link>
            }
          />
        ) : detailError && selectedId ? (
          <EmptyState
            icon={<SearchX className="h-4 w-4" />}
            title="Couldn't load this role"
            description={<span title={detailError}>Something went wrong while loading it.</span>}
            action={<Button onClick={() => { setDetailLoading(true); setDetailError(null); void loadDetail(selectedId); }}>Retry</Button>}
          />
        ) : (
          <EmptyState
            icon={<Briefcase className="h-4 w-4" />}
            title="Select a role"
            description="Its description, reports and drafts open here."
          />
        )}
      </div>
    );

  const feed = (
    <ActivityFeed
      lines={displayActivity}
      onClear={() =>
        api.clearActivity().then(() => {
          setLocalLogs([]);
          refreshActivity();
        })
      }
      fillHeight
      resizeKey="jobs-live-activity-v4"
    />
  );

  if (narrow) {
    // data-mobile-view lets globals.css turn Details into a normal scrolling page.
    return (
      <div className="flex min-h-0 flex-1 flex-col gap-2" data-mobile-view={mobileView}>
        <div role="group" aria-label="Jobs views" className="glass grid shrink-0 grid-cols-3 gap-1 rounded-xl p-1">
          {(["Roles", "Details", "Activity"] as const).map((name) => (
            <button key={name} type="button" aria-pressed={mobileView === name}
              onClick={() => setMobileView(name)}
              className="min-h-10 rounded-lg text-sm font-medium text-muted aria-pressed:bg-slate-900/10 aria-pressed:text-heading dark:aria-pressed:bg-white/10">
              {name}
            </button>
          ))}
        </div>
        <div className="flex min-h-0 flex-1 flex-col" hidden={mobileView !== "Roles"}>{roles}</div>
        <div className="flex min-h-0 flex-1 flex-col" hidden={mobileView !== "Details"}>{details}</div>
        <div className="flex min-h-0 flex-1 flex-col" hidden={mobileView !== "Activity"}>{feed}</div>
      </div>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <SplitGroup
        id="jobs-main-v5"
        orientation="horizontal"
        className="min-h-0 flex-1"
      >
        <SplitPanel
          id="jobs-roles"
          defaultSize={32}
          minSize={22}
          maxSize={42}
        >
          {roles}
        </SplitPanel>
        <SplitHandle />
        <SplitPanel
          id="jobs-artifacts"
          defaultSize={49}
          minSize={28}
          maxSize={58}
        >
          {details}
        </SplitPanel>
        <SplitHandle />
        <SplitPanel
          id="jobs-activity"
          defaultSize={19}
          minSize={14}
          maxSize={32}
        >
          {feed}
        </SplitPanel>
      </SplitGroup>
    </div>
  );
}
