"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ExternalLink, Radio, Radar, Search, Trash2, X } from "lucide-react";
import { ActivityFeed } from "@/components/signal/ActivityFeed";
import { CompanyLogo } from "@/components/signal/CompanyLogo";
import { JobArtifactPane } from "@/components/signal/JobArtifactPane";
import { NextActionBanner } from "@/components/signal/NextActionBanner";
import { VisaTags } from "@/components/signal/VisaTags";
import { SplitGroup, SplitHandle, SplitPanel } from "@/components/signal/SplitLayout";
import { api, JOB_LIST_STATUS_FILTERS } from "@/lib/api";
import { formatJobDate } from "@/lib/formatDate";
import {
  DEFAULT_JOB_ARTIFACT,
  normalizeArtifactKey,
  type JobArtifactKey,
} from "@/lib/jobArtifacts";
import { evalDealbreakers, filterAndSortJobs, JOB_SORT_OPTIONS, type JobSortKey } from "@/lib/jobSort";
import {
  jobKanbanColumn,
  JOB_PIPELINE_FILTERS,
  normalizePipelineFilter,
  PIPELINE_STAGE_STYLES,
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

function EvalScore({ job }: { job: Job }) {
  const raw = job.evaluation?.score ?? job.evaluation?.machine_summary?.score;
  if (raw == null || !Number.isFinite(Number(raw))) return null;
  const n = Number(raw);
  const stops = evalDealbreakers(job);
  const decision = job.evaluation?.machine_summary?.final_decision;
  return (
    <span
      title={
        stops.length
          ? `Qualify fit score · dealbreaker: ${stops[0]}`
          : `Qualify fit score${decision ? ` · ${decision}` : ""}`
      }
      className={cn(
        "inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-bold tabular-nums",
        stops.length
          ? "bg-rose-100 text-rose-700 dark:bg-rose-950/50 dark:text-rose-300"
          : n >= 4
            ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-300"
            : n >= 3.5
              ? "bg-amber-100 text-amber-800 dark:bg-amber-950/50 dark:text-amber-300"
              : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
      )}
    >
      {n.toFixed(1)}
      {stops.length ? " ✕" : ""}
    </span>
  );
}

export function JobsWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const narrow = useNarrow();

  const [jobs, setJobs] = useState<Job[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [artifact, setArtifact] = useState<JobArtifactKey>(DEFAULT_JOB_ARTIFACT);
  const [detail, setDetail] = useState<JobDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [activity, setActivity] = useState<ActivityLine[]>([]);
  const [localLogs, setLocalLogs] = useState<
    { message: string; company?: string | null; role?: string | null; job_id?: string | null }[]
  >([]);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [filtersReady, setFiltersReady] = useState(false);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [sort, setSort] = useState<JobSortKey>("newest");
  const [freshOnly, setFreshOnly] = useState(false);
  const [startupsOnly, setStartupsOnly] = useState(false);
  const [grad2026, setGrad2026] = useState(false);
  const [grad2027, setGrad2027] = useState(false);
  const [newGradOnly, setNewGradOnly] = useState(false);
  const [pollActivity, setPollActivity] = useState(false);
  /** When set, show inline delete confirm for this job id. */
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null);

  const fromUrlJob = searchParams.get("job");
  const fromUrlView = searchParams.get("view");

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

  const loadJobs = useCallback(async () => {
    try {
      const { jobs: list } = await api.jobs();
      setJobs(list);
      setListError(null);
      setSelectedId((current) => {
        const preferred = fromUrlJob ?? current;
        if (preferred && list.some((j) => j.id === preferred)) return preferred;
        return list[0]?.id ?? null;
      });
      if (fromUrlJob && !list.some((j) => j.id === fromUrlJob)) {
        saveSession({ jobId: null });
      }
    } catch (e) {
      setListError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [fromUrlJob]);

  const loadDetail = useCallback(async (id: string) => {
    setDetailLoading(true);
    setDetailError(null);
    try {
      const d = await api.job(id);
      setDetail(d);
    } catch (e) {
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
    } finally {
      setDetailLoading(false);
    }
  }, []);

  const refreshActivity = useCallback(async () => {
    try {
      const { lines } = await api.activity();
      setActivity(lines);
    } catch {
      /* offline */
    }
  }, []);

  // Mount once — do not re-fetch the full list when URL job/view params sync.
  useEffect(() => {
    const prefs = loadJobsFilterPrefs();
    setQuery(prefs.query);
    setStatusFilter(normalizePipelineFilter(prefs.statusFilter));
    setSort(prefs.sort);
    setFreshOnly(prefs.freshOnly);
    setStartupsOnly(prefs.startupsOnly);
    setGrad2026(prefs.grad2026);
    setGrad2027(prefs.grad2027);
    setNewGradOnly(prefs.newGradOnly);
    setPollActivity(loadLiveUpdatePrefs().pollActivity);
    setFiltersReady(true);
    void loadJobs();
    void refreshActivity();
    void prefetchResumeOptions();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- intentional cold-load only
  }, []);

  useEffect(() => {
    if (!filtersReady) return;
    const prefs: JobsFilterPrefs = {
      query,
      statusFilter,
      sort,
      freshOnly,
      startupsOnly,
      grad2026,
      grad2027,
      newGradOnly,
    };
    saveJobsFilterPrefs(prefs);
  }, [
    filtersReady,
    query,
    statusFilter,
    sort,
    freshOnly,
    startupsOnly,
    grad2026,
    grad2027,
    newGradOnly,
  ]);

  useVisibleInterval(refreshActivity, 8000, pollActivity);

  useEffect(() => {
    setArtifact(normalizeArtifactKey(fromUrlView));
  }, [fromUrlView]);

  useEffect(() => {
    if (loading) return;
    // Only adopt URL job when it still exists in the loaded list (avoids stale IDs after wipe).
    if (fromUrlJob && jobs.some((j) => j.id === fromUrlJob)) {
      setSelectedId(fromUrlJob);
    }
  }, [fromUrlJob, jobs, loading]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      setDetailError(null);
      setDetailLoading(false);
      return;
    }
    // Clear stale pane immediately so we never show another job's artifacts.
    setDetail((prev) => (prev && prev.job.id === selectedId ? prev : null));
    queueMicrotask(() => void loadDetail(selectedId));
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

  const filtered = useMemo(
    () =>
      filterAndSortJobs(jobs, {
        query,
        status: statusFilter,
        sort,
        gradYears,
        newGradOnly,
        minRelevance: null,
        freshOnly,
        startupsOnly,
      }),
    [jobs, query, statusFilter, sort, gradYears, newGradOnly, freshOnly, startupsOnly],
  );

  const updatePipelineStage = async (jobId: string, column: KanbanColumnId) => {
    const res = await api.updateJobKanbanColumn(jobId, column);
    setJobs((prev) => prev.map((j) => (j.id === jobId ? { ...j, ...res.job } : j)));
  };

  const selectJob = (id: string) => {
    setSelectedId(id);
    setArtifact(DEFAULT_JOB_ARTIFACT);
    saveSession({ jobId: id, step: "role" });
  };

  const onLog = (msg: string) => {
    setLocalLogs((prev) => [
      ...prev.slice(-20),
      {
        message: msg,
        company: detail?.job.company ?? null,
        role: detail?.job.title ?? null,
        job_id: detail?.job.id ?? selectedId,
      },
    ]);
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
      role: entry.role,
      job_id: entry.job_id,
    })),
  ];

  if (loading) {
    return <p className="py-20 text-center text-slate-500">Loading jobs…</p>;
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <SplitGroup
        id="jobs-main-v5"
        orientation={narrow ? "vertical" : "horizontal"}
        className="min-h-0 flex-1"
      >
        <SplitPanel
          id="jobs-roles"
          defaultSize={narrow ? 38 : 32}
          minSize={narrow ? 28 : 22}
          maxSize={narrow ? 55 : 42}
        >
        <div className="glass flex h-full min-h-0 flex-col overflow-hidden rounded-2xl">
          <div className="flex shrink-0 items-center justify-between gap-2 border-b glass-divider px-3 py-2">
            <h3 className="text-sm font-semibold text-heading">
              Roles{" "}
              <span className="font-normal text-slate-500">
                ({filtered.length}
                {query.trim() ? `/${jobs.length}` : ""})
              </span>
            </h3>
            <Link
              href="/scout"
              className="inline-flex items-center gap-1 rounded-full bg-sky-50 px-2.5 py-1 text-[10px] font-semibold text-sky-700 dark:bg-sky-950/50 dark:text-sky-300"
            >
              <Radar className="h-3 w-3" /> Scout / ingest
            </Link>
          </div>
          <div className="shrink-0 border-b glass-divider px-3 py-3 space-y-2.5">
            <label className="mb-0 block text-[10px] font-bold uppercase tracking-wide text-slate-500">
              Keyword
            </label>
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Title, company, pay…"
                className="glass-input w-full rounded-xl py-2.5 pl-10 pr-10 text-sm"
              />
              {query ? (
                <button
                  type="button"
                  onClick={() => setQuery("")}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-800"
                  aria-label="Clear search"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              ) : null}
            </div>
            <div className="grid grid-cols-2 gap-2">
              <label className="block">
                <span className="mb-1 block text-[10px] font-bold uppercase tracking-wide text-slate-500">
                  Pipeline stage
                </span>
                <select
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value)}
                  className="w-full rounded-xl border-2 border-sky-200 bg-white px-2.5 py-2 text-xs font-semibold text-slate-800 shadow-sm dark:border-sky-500/40 dark:bg-slate-900 dark:text-white"
                >
                  <option value="all">All stages</option>
                  {JOB_LIST_STATUS_FILTERS.map((s) => (
                    <option key={s.value} value={s.value}>
                      {s.label}
                    </option>
                  ))}
                </select>
              </label>
              <div className="block">
                <span className="mb-1 block text-[10px] font-bold uppercase tracking-wide text-slate-500">
                  Sort
                </span>
                <select
                  value={sort}
                  onChange={(e) => setSort(e.target.value as JobSortKey)}
                  className="w-full rounded-xl border border-sky-100 bg-white px-2.5 py-2 text-xs font-semibold text-slate-800 dark:border-sky-500/30 dark:bg-slate-900 dark:text-white"
                >
                  {JOB_SORT_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-3 text-[11px] font-semibold text-slate-600 dark:text-slate-300">
              <label
                className="inline-flex items-center gap-1.5"
                title="Only roles with a known posted date within 30 days. Undated postings are excluded."
              >
                <input type="checkbox" checked={freshOnly} onChange={(e) => setFreshOnly(e.target.checked)} />
                Fresh (≤30d)
              </label>
            </div>
            <details className="text-[11px] text-slate-600 dark:text-slate-300">
              <summary className="cursor-pointer select-none font-semibold text-slate-500 hover:text-slate-700 dark:hover:text-slate-200">
                More filters
              </summary>
              <div className="mt-2 flex flex-wrap gap-3 font-semibold">
                <label className="inline-flex items-center gap-1.5">
                  <input type="checkbox" checked={grad2026} onChange={(e) => setGrad2026(e.target.checked)} />
                  Grad 2026
                </label>
                <label className="inline-flex items-center gap-1.5">
                  <input type="checkbox" checked={grad2027} onChange={(e) => setGrad2027(e.target.checked)} />
                  Grad 2027
                </label>
                <label className="inline-flex items-center gap-1.5">
                  <input type="checkbox" checked={newGradOnly} onChange={(e) => setNewGradOnly(e.target.checked)} />
                  New-grad friendly
                </label>
                <label
                  className="inline-flex items-center gap-1.5 text-sky-700 dark:text-sky-300"
                  title="When off, Jobs won't poll the activity feed every few seconds. Pipeline/Path A still refresh when you start them."
                >
                  <input
                    type="checkbox"
                    checked={pollActivity}
                    onChange={(e) => {
                      const next = e.target.checked;
                      setPollActivity(next);
                      saveLiveUpdatePrefs({ ...loadLiveUpdatePrefs(), pollActivity: next });
                    }}
                  />
                  Live updates
                </label>
              </div>
            </details>
          </div>
          <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto p-2">
            {listError && !jobs.length ? (
              <div className="px-3 py-10 text-center">
                <p className="text-sm font-semibold text-red-600">Can&apos;t load roles</p>
                <p className="mt-1 text-xs text-slate-500">{listError}</p>
                <button
                  type="button"
                  onClick={() => void loadJobs()}
                  className="btn-primary mt-3 inline-flex text-xs"
                >
                  Retry
                </button>
              </div>
            ) : !jobs.length ? (
              <div className="px-3 py-10 text-center">
                <p className="text-sm font-semibold text-slate-700 dark:text-slate-200">No roles yet</p>
                <p className="mt-1 text-xs text-slate-500">
                  Automate discovery or manually ingest a posting from Scout.
                </p>
                <Link href="/scout" className="btn-primary mt-4 inline-flex text-sm">
                  Open Scout
                </Link>
              </div>
            ) : !filtered.length ? (
              <p className="px-2 py-8 text-center text-sm text-slate-500">
                No roles match. Clear search, turn off Fresh (≤30d), or scout new roles.
              </p>
            ) : (
              filtered.map((j) => {
                const active = j.id === selectedId;
                const applyHref =
                  [j.ats?.apply_url, j.apply_url, j.source_url].find(
                    (u) => u && !/linkedin\.com|indeed\.com|joinhandshake\.com/i.test(u),
                  ) ||
                  j.apply_url ||
                  j.ats?.apply_url ||
                  j.source_url ||
                  null;
                const confirmDelete = pendingDeleteId === j.id;
                return (
                  <div
                    key={j.id}
                    onClick={() => selectJob(j.id)}
                    className={cn(
                      "w-full cursor-pointer rounded-xl px-3 py-2.5 text-left transition",
                      active
                        ? "bg-sky-50 ring-1 ring-sky-200 dark:bg-sky-950/40 dark:ring-sky-500/30"
                        : "glass-nested ring-1 ring-black/[0.04] hover:bg-white/50 dark:ring-white/10 dark:hover:bg-white/5",
                    )}
                  >
                    <div className="flex gap-2.5">
                      <CompanyLogo domain={j.company_domain} company={j.company} size={32} />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-start gap-2">
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-[10px] font-semibold uppercase tracking-wide text-sky-700 dark:text-sky-400">
                              {j.company}
                            </p>
                            <p className="truncate text-sm font-semibold text-heading">
                              {j.title}
                            </p>
                            <p className="mt-0.5 truncate text-[11px] text-slate-500">
                              <PostedMeta job={j} />
                              <span className="text-slate-300"> · </span>
                              <span title="When OpenRole scouted / ingested this role">
                                Scouted {formatJobDate(j.created_at)}
                              </span>
                            </p>
                            <div className="mt-1 flex items-center gap-1.5">
                              <VisaTags visa={j.visa} size="sm" />
                              <EvalScore job={j} />
                              <div
                                data-job-row-actions
                                className="relative ml-auto flex shrink-0 items-center gap-0.5"
                                onClick={(e) => e.stopPropagation()}
                                onKeyDown={(e) => e.stopPropagation()}
                              >
                                <Link
                                  href={`/?job=${j.id}&step=qualify`}
                                  title="Open in Signal"
                                  aria-label="Open in Signal"
                                  onClick={() => saveSession({ jobId: j.id, step: "qualify" })}
                                  className="rounded-md p-1 text-violet-600 hover:bg-violet-50 dark:text-violet-300 dark:hover:bg-violet-950/40"
                                >
                                  <Radio className="h-3.5 w-3.5" />
                                </Link>
                                {applyHref ? (
                                  <a
                                    href={applyHref}
                                    target="_blank"
                                    rel="noreferrer"
                                    title="Open application"
                                    aria-label="Open application"
                                    className="rounded-md p-1 text-emerald-600 hover:bg-emerald-50 dark:text-emerald-300 dark:hover:bg-emerald-950/40"
                                  >
                                    <ExternalLink className="h-3.5 w-3.5" />
                                  </a>
                                ) : null}
                                <button
                                  type="button"
                                  title="Delete role"
                                  aria-label="Delete role"
                                  onClick={() =>
                                    setPendingDeleteId(confirmDelete ? null : j.id)
                                  }
                                  className="rounded-md p-1 text-red-500 hover:bg-red-50 dark:hover:bg-red-950/30"
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                </button>
                                {confirmDelete ? (
                                  <div className="absolute right-0 top-full z-20 mt-1 w-52 rounded-xl border border-slate-200 bg-white p-2.5 shadow-lg dark:border-slate-700 dark:bg-slate-900">
                                    <p className="text-[11px] font-semibold text-heading">
                                      Delete this role?
                                    </p>
                                    <p className="mt-0.5 text-[10px] text-muted">
                                      Removes drafts too. Cannot undo.
                                    </p>
                                    <div className="mt-2 flex gap-1.5">
                                      <button
                                        type="button"
                                        className="flex-1 rounded-lg border border-slate-200 px-2 py-1 text-[10px] font-semibold text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-800"
                                        onClick={() => setPendingDeleteId(null)}
                                      >
                                        Cancel
                                      </button>
                                      <button
                                        type="button"
                                        className="flex-1 rounded-lg bg-red-600 px-2 py-1 text-[10px] font-semibold text-white hover:bg-red-500"
                                        onClick={async () => {
                                          setPendingDeleteId(null);
                                          await api.deleteJob(j.id);
                                          if (selectedId === j.id) {
                                            setSelectedId(null);
                                            setDetail(null);
                                          }
                                          await loadJobs();
                                        }}
                                      >
                                        Delete
                                      </button>
                                    </div>
                                  </div>
                                ) : null}
                              </div>
                            </div>
                          </div>
                          <div
                            className="flex shrink-0 items-center gap-1"
                            onClick={(e) => e.stopPropagation()}
                            onKeyDown={(e) => e.stopPropagation()}
                          >
                            <select
                              value={jobKanbanColumn(j)}
                              onChange={(e) =>
                                updatePipelineStage(j.id, e.target.value as KanbanColumnId)
                              }
                              className={cn(
                                "max-w-[9rem] rounded-lg border px-1.5 py-1 text-[10px] font-bold",
                                PIPELINE_STAGE_STYLES[jobKanbanColumn(j)] ??
                                  PIPELINE_STAGE_STYLES.discovered,
                              )}
                              aria-label="Pipeline stage"
                            >
                              {JOB_PIPELINE_FILTERS.map((s) => (
                                <option key={s.value} value={s.value}>
                                  {s.label}
                                </option>
                              ))}
                            </select>
                          </div>
                        </div>
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
        </SplitPanel>
        <SplitHandle />
        <SplitPanel
          id="jobs-artifacts"
          defaultSize={narrow ? 42 : 49}
          minSize={narrow ? 25 : 28}
          maxSize={narrow ? 60 : 58}
        >          {detail && selectedId === detail.job.id ? (
            <div className="flex h-full min-h-0 flex-col gap-2">
              <NextActionBanner
                className="shrink-0"
                pipeline={detail.pipeline}
                jobId={detail.job.id}
                onStepClick={(step) => {
                  const view =
                    step === "apply"
                      ? "resume"
                      : step === "apply_assist"
                        ? "application"
                        : step === "research" || step === "outreach"
                          ? "people"
                          : step === "qualify" || step === "people"
                            ? step
                            : artifact;
                  setArtifact(normalizeArtifactKey(view));
                }}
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
          ) : (
            <div className="glass flex h-full flex-col items-center justify-center gap-3 rounded-2xl p-8 text-center text-sm text-slate-500">
              {!jobs.length ? (
                <>
                  <p>Jobs is for reviewing and re-running pipeline stages.</p>
                  <Link href="/scout" className="btn-primary text-sm">
                    Scout or ingest a role
                  </Link>
                </>
              ) : !selectedId ? (
                "Select a role to re-run stages and review artifacts."
              ) : detailLoading ? (
                <p className="text-slate-500">Loading role details…</p>
              ) : detailError ? (
                <>
                  <p className="max-w-sm text-red-600 dark:text-red-400">{detailError}</p>
                  <button
                    type="button"
                    className="rounded-full bg-sky-600 px-4 py-2 text-xs font-semibold text-white"
                    onClick={() => selectedId && void loadDetail(selectedId)}
                  >
                    Retry
                  </button>
                </>
              ) : (
                "Select a role to re-run stages and review artifacts."
              )}
            </div>
          )}
        </SplitPanel>
        <SplitHandle />
        <SplitPanel
          id="jobs-activity"
          defaultSize={narrow ? 20 : 19}
          minSize={narrow ? 14 : 14}
          maxSize={narrow ? 35 : 32}
        >          <ActivityFeed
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
        </SplitPanel>
      </SplitGroup>
    </div>
  );
}

function PostedMeta({ job }: { job: Job }) {
  const days = job.rank?.age_days;
  const unknown = job.rank?.date_unknown || job.posted_at == null || days == null;
  if (unknown) {
    return (
      <span title="Employer posted date unknown — kept in the list">
        Posted unknown
      </span>
    );
  }
  return (
    <span title="Days since employer posted date">
      Posted {days}d
    </span>
  );
}
