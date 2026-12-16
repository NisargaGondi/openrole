"use client";

import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AlertCircle, Check, ChevronDown, Radar, RotateCw, Search, WifiOff, X } from "lucide-react";
import { ActivityFeed } from "@/components/signal/ActivityFeed";
import { AutopilotBar } from "@/components/signal/AutopilotBar";
import { SignalTip } from "@/components/signal/DailySignalBar";
import { TodayBar } from "@/components/signal/TodayBar";
import { JobHeaderCard } from "@/components/signal/JobHeaderCard";
import { RolePipelineBar } from "@/components/signal/RolePipelineBar";
import { displaySteps, jobsHref } from "@/lib/jobArtifacts";
import { PipelineRail } from "@/components/signal/PipelineRail";
import { SignalCenterPanel } from "@/components/signal/SignalCenterPanel";
import { SplitGroup, SplitHandle, SplitPanel } from "@/components/signal/SplitLayout";
import { Badge, Button, EmptyState, IconButton, Skeleton } from "@/components/signal/ui";
import { api } from "@/lib/api";
import { usePipelineRun } from "@/components/signal/PipelineRunProvider";
import { loadSession, saveSession, sessionFromSearchParams } from "@/lib/session";
import { loadLiveUpdatePrefs } from "@/lib/uiPrefs";
import { useNarrow } from "@/lib/useNarrow";
import { useVisibleInterval } from "@/lib/useVisibleInterval";
import type { ActivityLine, Job, JobDetail } from "@/lib/types";
import { cn } from "@/lib/utils";

const LINK_BUTTON = {
  primary:
    "bg-gradient-to-br from-[#0b7ea8] to-[#2f9b78] text-white shadow-sm shadow-sky-900/20 hover:brightness-110",
  secondary:
    "border border-slate-200/80 bg-white/60 text-slate-700 hover:border-slate-300 hover:bg-white/90 dark:border-white/10 dark:bg-white/[0.04] dark:text-slate-200 dark:hover:border-white/20 dark:hover:bg-white/[0.08]",
} as const;

/** Next.js <Link> styled like <Button size="md">. */
function linkButton(variant: keyof typeof LINK_BUTTON) {
  return cn(
    "inline-flex h-8 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg px-3 text-xs font-semibold outline-none transition",
    "focus-visible:ring-2 focus-visible:ring-sky-500/40",
    LINK_BUTTON[variant],
  );
}

/* ------------------------------------------------------------------ */
/* Role picker: searchable combobox over every tracked role            */
/* ------------------------------------------------------------------ */

const MAX_RESULTS = 50;

type Placement = { left: number; width: number; maxHeight: number; top?: number; bottom?: number };

function placePopover(trigger: HTMLElement): Placement {
  const r = trigger.getBoundingClientRect();
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const pad = 8;
  const gap = 6;
  const width = Math.min(Math.max(r.width, 440), vw - pad * 2);
  const left = Math.min(Math.max(pad, r.left), vw - width - pad);
  const below = vh - r.bottom - gap - pad;
  const above = r.top - gap - pad;
  const up = below < 280 && above > below;
  return up
    ? { left, width, bottom: vh - r.top + gap, maxHeight: Math.min(440, above) }
    : { left, width, top: r.bottom + gap, maxHeight: Math.min(440, below) };
}

function fold(s: string) {
  return s.toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "");
}

function statusTone(status: string) {
  const s = status.toLowerCase();
  if (s === "applied") return "info" as const;
  if (s.includes("interview") || s === "offer") return "success" as const;
  return "neutral" as const;
}

function RolePicker({
  jobs,
  value,
  onChange,
  labelledBy,
}: {
  jobs: Job[];
  value: string;
  onChange: (id: string) => void;
  labelledBy?: string;
}) {
  const baseId = useId();
  const listId = `${baseId}-list`;
  const optionId = (i: number) => `${baseId}-opt-${i}`;
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [placement, setPlacement] = useState<Placement | null>(null);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const open = placement !== null;

  const current = jobs.find((j) => j.id === value);
  const currentLabel = current ? `${current.company || "Company"} · ${current.title || "Role"}` : "Choose a role";

  const index = useMemo(
    () =>
      jobs.map((job) => ({
        job,
        company: fold(job.company ?? ""),
        text: fold(`${job.company ?? ""} ${job.title ?? ""} ${job.status_label ?? ""} ${(job.locations ?? []).join(" ")}`),
      })),
    [jobs],
  );

  const { results, total } = useMemo(() => {
    const q = fold(query.trim());
    if (!q) {
      // Current role first, then the list in its usual order.
      const rest = jobs.filter((j) => j.id !== value);
      const list = current ? [current, ...rest] : rest;
      return { results: list.slice(0, MAX_RESULTS), total: jobs.length };
    }
    const tokens = q.split(/\s+/).filter(Boolean);
    const first = tokens[0];
    const matches = index
      .filter((entry) => tokens.every((t) => entry.text.includes(t)))
      .map((entry, order) => ({
        job: entry.job,
        order,
        rank: entry.company.startsWith(first) ? 0 : entry.company.includes(first) ? 1 : 2,
      }))
      .sort((a, b) => a.rank - b.rank || a.order - b.order);
    return { results: matches.slice(0, MAX_RESULTS).map((m) => m.job), total: matches.length };
  }, [query, index, jobs, value, current]);

  const activeIndex = results.length ? Math.min(active, results.length - 1) : -1;

  const close = useCallback((refocus = false) => {
    setPlacement(null);
    if (refocus) triggerRef.current?.focus();
  }, []);

  const openPicker = () => {
    if (!triggerRef.current) return;
    setQuery("");
    setActive(0);
    setPlacement(placePopover(triggerRef.current));
  };

  const pick = (id: string) => {
    close(true);
    if (id !== value) onChange(id);
  };

  // Outside click, resize and page scroll while open.
  useEffect(() => {
    if (!open) return;
    inputRef.current?.focus();
    const onPointer = (e: MouseEvent) => {
      const t = e.target as Node;
      if (triggerRef.current?.contains(t) || popRef.current?.contains(t)) return;
      close();
    };
    const reposition = (e?: Event) => {
      if (e && popRef.current && e.target instanceof Node && popRef.current.contains(e.target)) return;
      if (triggerRef.current) setPlacement(placePopover(triggerRef.current));
    };
    window.addEventListener("mousedown", onPointer);
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", reposition, true);
    return () => {
      window.removeEventListener("mousedown", onPointer);
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", reposition, true);
    };
  }, [open, close]);

  // Keep the highlighted option visible while moving with the keyboard.
  useEffect(() => {
    if (!open || activeIndex < 0) return;
    document.getElementById(`${baseId}-opt-${activeIndex}`)?.scrollIntoView({ block: "nearest" });
  }, [open, activeIndex, baseId]);

  const onInputKeyDown = (e: ReactKeyboardEvent<HTMLInputElement>) => {
    const n = results.length;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (n) setActive((activeIndex + 1) % n);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (n) setActive((activeIndex - 1 + n) % n);
    } else if (e.key === "PageDown") {
      e.preventDefault();
      if (n) setActive(Math.min(n - 1, activeIndex + 8));
    } else if (e.key === "PageUp") {
      e.preventDefault();
      if (n) setActive(Math.max(0, activeIndex - 8));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const job = results[activeIndex];
      if (job) pick(job.id);
    } else if (e.key === "Escape") {
      e.preventDefault();
      close(true);
    } else if (e.key === "Tab") {
      close();
    }
  };

  const footer = !query.trim()
    ? total > results.length
      ? `Showing ${results.length} of ${total.toLocaleString()} roles. Type to search the rest.`
      : `${total.toLocaleString()} ${total === 1 ? "role" : "roles"}`
    : total > results.length
      ? `Showing ${results.length} of ${total.toLocaleString()} matches. Keep typing to narrow it down.`
      : `${total.toLocaleString()} ${total === 1 ? "match" : "matches"}`;

  const style: CSSProperties | undefined = placement
    ? {
        position: "fixed",
        left: placement.left,
        width: placement.width,
        maxHeight: placement.maxHeight,
        top: placement.top,
        bottom: placement.bottom,
      }
    : undefined;

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-labelledby={labelledBy ? `${labelledBy} ${baseId}-value` : undefined}
        title={currentLabel}
        onClick={() => (open ? close() : openPicker())}
        onKeyDown={(e) => {
          if ((e.key === "ArrowDown" || e.key === "ArrowUp") && !open) {
            e.preventDefault();
            openPicker();
          }
        }}
        className={cn(
          "inline-flex h-8 w-full min-w-0 items-center gap-2 rounded-lg border px-2.5 text-left text-xs outline-none transition-colors",
          "border-slate-200/80 bg-white/50 text-slate-700 hover:border-slate-300 focus-visible:ring-2 focus-visible:ring-sky-500/40",
          "dark:border-white/10 dark:bg-white/[0.03] dark:text-slate-200 dark:hover:border-white/20",
          open && "border-sky-500/40 dark:border-sky-400/40",
        )}
      >
        <span id={`${baseId}-value`} className="min-w-0 flex-1 truncate">
          <span className="font-semibold text-heading">{current?.company || "Company"}</span>
          <span className="text-muted"> · {current?.title || "Role"}</span>
        </span>
        <ChevronDown className={cn("h-3.5 w-3.5 shrink-0 opacity-60 transition-transform", open && "rotate-180")} />
      </button>

      {placement && typeof document !== "undefined"
        ? createPortal(
            <div
              ref={popRef}
              style={style}
              className={cn(
                "z-[200] flex flex-col overflow-hidden rounded-xl border shadow-xl backdrop-blur-xl",
                "border-slate-200/80 bg-white/95 shadow-slate-900/10",
                "dark:border-white/10 dark:bg-slate-900/95 dark:shadow-black/50",
              )}
            >
              <div className="flex shrink-0 items-center gap-2 border-b border-slate-200/70 pl-3 pr-1.5 dark:border-white/10">
                <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden />
                <input
                  ref={inputRef}
                  type="text"
                  role="combobox"
                  aria-expanded
                  aria-controls={listId}
                  aria-autocomplete="list"
                  aria-activedescendant={activeIndex >= 0 ? optionId(activeIndex) : undefined}
                  aria-label="Search roles"
                  placeholder="Search company, title or location"
                  autoComplete="off"
                  spellCheck={false}
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    setActive(0);
                  }}
                  onKeyDown={onInputKeyDown}
                  className="h-10 min-w-0 flex-1 bg-transparent text-sm text-heading outline-none placeholder:text-slate-400 dark:placeholder:text-slate-500"
                />
                {query ? (
                  <IconButton
                    label="Clear search"
                    icon={<X className="h-3.5 w-3.5" />}
                    onClick={() => {
                      setQuery("");
                      setActive(0);
                      inputRef.current?.focus();
                    }}
                  />
                ) : null}
              </div>

              {results.length ? (
                <ul
                  id={listId}
                  role="listbox"
                  aria-label="Roles"
                  className="min-h-0 flex-1 overflow-y-auto overscroll-contain p-1"
                >
                  {results.map((job, i) => {
                    const selected = job.id === value;
                    const location = job.locations?.[0];
                    return (
                      <li
                        key={job.id}
                        id={optionId(i)}
                        role="option"
                        aria-selected={selected}
                        onMouseMove={() => {
                          if (i !== activeIndex) setActive(i);
                        }}
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={() => pick(job.id)}
                        className={cn(
                          "flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5",
                          i === activeIndex && "bg-slate-100 dark:bg-white/[0.07]",
                        )}
                      >
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-xs font-medium text-heading">{job.title || "Role"}</span>
                          <span className="block truncate text-[11px] text-muted">
                            {job.company || "Company"}
                            {location ? ` · ${location}` : ""}
                          </span>
                        </span>
                        {job.status && job.status !== "discovered" && job.status_label ? (
                          <Badge tone={statusTone(job.status)}>{job.status_label}</Badge>
                        ) : null}
                        <Check
                          className={cn("h-3.5 w-3.5 shrink-0 text-sky-500", selected ? "opacity-100" : "opacity-0")}
                          aria-hidden
                        />
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <p className="px-3 py-8 text-center text-xs text-muted">No roles match “{query.trim()}”.</p>
              )}

              <p className="shrink-0 border-t border-slate-200/70 px-3 py-1.5 text-[11px] text-muted dark:border-white/10">
                {footer}
              </p>
            </div>,
            document.body,
          )
        : null}
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Loading layout                                                      */
/* ------------------------------------------------------------------ */

function RailSkeleton() {
  return (
    <div className="glass flex h-full min-h-0 flex-col gap-2 rounded-2xl p-3" aria-hidden>
      <Skeleton className="mb-1 h-4 w-20" />
      {Array.from({ length: 7 }, (_, i) => (
        <div key={i} className="flex items-center gap-2.5 px-1 py-1">
          <Skeleton className="h-7 w-7 rounded-full" />
          <Skeleton className="h-3 w-16" />
        </div>
      ))}
    </div>
  );
}

function CenterSkeleton() {
  return (
    <div className="glass flex h-full min-h-0 flex-col gap-3 rounded-2xl p-4" aria-hidden>
      <div className="flex items-center justify-between">
        <Skeleton className="h-4 w-32" />
        <Skeleton className="h-7 w-7 rounded-lg" />
      </div>
      <Skeleton className="min-h-24 w-full flex-1 rounded-xl" />
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {Array.from({ length: 6 }, (_, i) => (
          <Skeleton key={i} className="h-12 rounded-xl" />
        ))}
      </div>
    </div>
  );
}

/** Placeholder for the whole Signal page while roles load. */
export function SignalSkeleton() {
  return (
    <div className="signal-page" aria-busy="true" aria-label="Loading Signal">
      <div className="mb-2 shrink-0 space-y-2">
        <div className="glass space-y-3 rounded-2xl px-3 py-3">
          <div className="flex items-center gap-5">
            <Skeleton className="h-4 w-20" />
            <Skeleton className="h-3.5 w-28" />
            <Skeleton className="h-3.5 w-16" />
            <Skeleton className="hidden h-3.5 w-36 sm:block" />
            <Skeleton className="ml-auto h-7 w-20 rounded-lg" />
          </div>
          <div className="flex items-center gap-5">
            <Skeleton className="h-4 w-20" />
            <Skeleton className="h-3.5 w-44" />
            <Skeleton className="ml-auto h-7 w-20 rounded-lg" />
          </div>
        </div>
        <Skeleton className="h-8 w-full max-w-xl rounded-lg" />
        <div className="glass flex items-center gap-3 rounded-2xl p-3">
          <Skeleton className="h-11 w-11 rounded-xl" />
          <div className="flex-1 space-y-2">
            <Skeleton className="h-4 w-72 max-w-full" />
            <Skeleton className="h-3 w-48" />
          </div>
          <Skeleton className="hidden h-8 w-28 rounded-lg sm:block" />
        </div>
      </div>
      <div className="grid min-h-0 flex-1 gap-2 lg:grid-cols-[16fr_64fr_20fr]">
        <div className="hidden lg:block">
          <RailSkeleton />
        </div>
        <CenterSkeleton />
        <div className="glass hidden space-y-3 rounded-2xl p-4 lg:block" aria-hidden>
          <Skeleton className="h-4 w-28" />
          <Skeleton className="h-14 w-full rounded-xl" />
          <Skeleton className="h-14 w-full rounded-xl" />
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Signal page                                                         */
/* ------------------------------------------------------------------ */

export function MissionControl() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const narrow = useNarrow();

  const [jobs, setJobs] = useState<Job[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loadedDetail, setDetail] = useState<JobDetail | null>(null);
  const detail = loadedDetail?.job.id === selectedId ? loadedDetail : null;
  const detailRequest = useRef(0);
  const [activeStep, setActiveStep] = useState("qualify");
  const [activity, setActivity] = useState<ActivityLine[]>([]);
  const [localLogs, setLocalLogs] = useState<
    { message: string; company?: string | null; role?: string | null; job_id?: string | null }[]
  >([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // Read once on the client; only switches polling on or off (nothing rendered depends on it).
  const [pollActivity] = useState(() => loadLiveUpdatePrefs().pollActivity);
  const { isRunning } = usePipelineRun();
  const running = isRunning(selectedId ?? undefined);
  const roleLabelId = useId();

  const fromUrl = sessionFromSearchParams(searchParams);

  // Sync URL / sessionStorage when search params change (deferred to avoid sync setState in effect).
  // Only adopt a job id after jobs have loaded and the id still exists.
  useEffect(() => {
    const stored = loadSession();
    queueMicrotask(() => {
      setActiveStep(fromUrl.step ?? stored.step ?? "qualify");
      if (loading) return;
      const candidate = [fromUrl.jobId, stored.jobId].find((id) => id && jobs.some((job) => job.id === id));
      setSelectedId(candidate ?? jobs[0]?.id ?? null);
    });
  }, [fromUrl.jobId, fromUrl.step, jobs, loading]);

  const persist = useCallback(
    (jobId: string | null, step: string) => {
      saveSession({ jobId, step });
      const q = new URLSearchParams();
      if (jobId) q.set("job", jobId);
      if (step) q.set("step", step);
      const next = `/?${q.toString()}`;
      if (typeof window !== "undefined") {
        const cur = `${window.location.pathname}${window.location.search}`;
        if (cur === next || (cur === "/" && next === "/?")) return;
      }
      router.replace(next, { scroll: false });
    },
    [router],
  );

  const refreshActivity = useCallback(async () => {
    await api.activity().then(({ lines }) => setActivity(lines), () => {
      /* Preserve the last activity feed while offline. */
    });
  }, []);

  const loadJobs = useCallback(async () => {
    await api.jobs().then(({ jobs: list }) => {
      setJobs(list);
      setError(null);
    }, (e) => {
      setError(String(e));
    }).finally(() => setLoading(false));
  }, []);

  const loadDetail = useCallback(async (id: string) => {
    const request = ++detailRequest.current;
    try {
      const d = await api.job(id);
      if (request !== detailRequest.current) return;
      setDetail(d);
      setError(null);
    } catch (e) {
      if (request !== detailRequest.current) return;
      const msg = e instanceof Error ? e.message : String(e);
      setDetail(null);
      if (/job not found/i.test(msg)) {
        setSelectedId((cur) => (cur === id ? null : cur));
        saveSession({ jobId: null });
        setError(null);
        return;
      }
      setError(msg);
    }
  }, []);

  // Cold-load once; activity polls separately. Avoids remount refetch loops from URL sync.
  useEffect(() => {
    void loadJobs();
    void refreshActivity();
  }, [loadJobs, refreshActivity]);

  useVisibleInterval(refreshActivity, 8000, pollActivity);

  useEffect(() => {
    if (!selectedId) return;
    queueMicrotask(() => void loadDetail(selectedId));
  }, [selectedId, running, loadDetail]);

  const setStep = (step: string) => {
    setActiveStep(step);
    if (selectedId) persist(selectedId, step);
  };

  const appendLocalLog = (msg: string) => {
    const selected = detail?.job ?? (selectedId ? jobs.find((j) => j.id === selectedId) : undefined);
    setLocalLogs((prev) => [
      ...prev.slice(-20),
      {
        message: msg,
        company: selected?.company ?? null,
        role: selected?.title ?? null,
        job_id: selected?.id ?? selectedId,
      },
    ]);
    void refreshActivity();
  };

  const displayActivity: ActivityLine[] = [
    ...activity,
    ...localLogs.map((entry, i) => ({
      id: 9000 + i,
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
    return <SignalSkeleton />;
  }

  if (error && !jobs.length) {
    return (
      <div className="glass mx-auto mt-10 max-w-md rounded-2xl">
        <EmptyState
          icon={<WifiOff className="h-4 w-4" />}
          title="Can't reach OpenRole"
          description={
            <span title={error}>Your roles couldn&apos;t be loaded. Make sure OpenRole is running, then try again.</span>
          }
          action={
            <Button variant="secondary" icon={<RotateCw className="h-3.5 w-3.5" />} onClick={() => { setLoading(true); void loadJobs(); }}>
              Retry
            </Button>
          }
        />
      </div>
    );
  }

  if (!jobs.length) {
    return (
      <div className="glass mx-auto mt-10 max-w-md rounded-2xl">
        <EmptyState
          icon={<Radar className="h-4 w-4" />}
          title="Start with one role"
          description="Find a few matches in Scout or paste a job posting. Signal then shows the next step."
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <Link href="/scout" className={linkButton("primary")}>
                Open Scout
              </Link>
              <Link href="/scout?mode=manual" className={linkButton("secondary")}>
                Paste a posting
              </Link>
            </div>
          }
        />
      </div>
    );
  }

  const job = detail?.job ?? (selectedId ? jobs.find((j) => j.id === selectedId) : undefined);

  if (!job) {
    return <SignalSkeleton />;
  }

  return (
    <div className="signal-page">
      {error ? (
        <div
          role="alert"
          className="mb-2 flex shrink-0 items-center gap-2 rounded-xl border border-rose-200/70 bg-rose-50/80 py-1 pl-3 pr-1 text-xs text-rose-700 dark:border-rose-500/25 dark:bg-rose-500/10 dark:text-rose-200"
        >
          <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden />
          <span className="min-w-0 flex-1 truncate" title={error}>
            Couldn&apos;t load this role. {error}
          </span>
          {selectedId ? (
            <Button variant="ghost" size="sm" icon={<RotateCw className="h-3.5 w-3.5" />} onClick={() => void loadDetail(selectedId)}>
              Retry
            </Button>
          ) : null}
        </div>
      ) : null}

      <div className="mb-2 shrink-0 space-y-2">
        <section className="glass rounded-2xl" aria-label="Daily summary">
          <TodayBar />
          <div className="mx-3 border-t border-slate-200/60 dark:border-white/[0.07]" />
          <AutopilotBar onQueued={appendLocalLog} />
        </section>

        <div className="flex min-h-8 flex-wrap items-center gap-x-4 gap-y-1.5 px-1">
          {jobs.length > 1 ? (
            <div className="flex min-w-0 flex-1 items-center gap-2 sm:max-w-xl">
              <span id={roleLabelId} className="shrink-0 text-xs font-medium text-muted">
                Role
              </span>
              <RolePicker
                jobs={jobs}
                value={selectedId ?? job.id}
                labelledBy={roleLabelId}
                onChange={(id) => {
                  setSelectedId(id);
                  persist(id, activeStep);
                }}
              />
            </div>
          ) : null}
          <SignalTip className="hidden sm:ml-auto sm:flex sm:max-w-md" />
        </div>

        <JobHeaderCard job={job} compact />
        {detail ? (
          <RolePipelineBar
            job={detail.job}
            pipeline={detail.pipeline}
            onRefresh={() => selectedId && loadDetail(selectedId)}
            onLog={appendLocalLog}
            onOpenView={(view) => view === "people" ? router.push(jobsHref(detail.job.id, "people")) : setStep(view === "application" ? "apply_assist" : view)}
          />
        ) : null}
      </div>

      {narrow ? (
        // Phones and narrow windows: the page scrolls and each panel keeps its own height.
        // A vertical split had no fixed height here, so the panels collapsed onto each other.
        <div className="space-y-2">
          <div className="max-h-[22rem] overflow-y-auto">
            {detail ? (
              <PipelineRail pipeline={displaySteps(detail.job, detail.pipeline)} activeStep={activeStep} onStepClick={setStep} />
            ) : (
              <RailSkeleton />
            )}
          </div>
          <div className="h-[70dvh] min-h-[28rem]">
            {detail ? (
              <SignalCenterPanel
                detail={detail}
                activeStep={activeStep}
                onRefresh={() => selectedId && loadDetail(selectedId)}
                onLog={appendLocalLog}
                onStepDone={setStep}
              />
            ) : (
              <CenterSkeleton />
            )}
          </div>
          <div className="h-[22rem]">
            <ActivityFeed
              lines={displayActivity}
              busy={running}
              busyLabel="Pipeline running…"
              onClear={() => api.clearActivity().then(() => { setLocalLogs([]); refreshActivity(); })}
              fillHeight
              resizeKey="signal-live-activity"
            />
          </div>
        </div>
      ) : (
      <SplitGroup
        id="signal-main-v4"
        orientation="horizontal"
        className="min-h-0 flex-1"
      >
        <SplitPanel
          id="signal-rail"
          defaultSize={16}
          minSize={12}
          maxSize={26}
        >
          {detail ? (
            <PipelineRail pipeline={displaySteps(detail.job, detail.pipeline)} activeStep={activeStep} onStepClick={setStep} fillHeight />
          ) : (
            <RailSkeleton />
          )}
        </SplitPanel>
        <SplitHandle />
        <SplitPanel id="signal-center" defaultSize={64} minSize={40}>
          {detail ? (
            <SignalCenterPanel
              detail={detail}
              activeStep={activeStep}
              onRefresh={() => selectedId && loadDetail(selectedId)}
              onLog={appendLocalLog}
              onStepDone={setStep}
            />
          ) : (
            <CenterSkeleton />
          )}
        </SplitPanel>
        <SplitHandle />
        <SplitPanel
          id="signal-activity"
          defaultSize={20}
          minSize={14}
          maxSize={32}
        >
          <ActivityFeed
            lines={displayActivity}
            busy={running}
            busyLabel="Pipeline running…"
            onClear={() => api.clearActivity().then(() => { setLocalLogs([]); refreshActivity(); })}
            fillHeight
            resizeKey="signal-live-activity"
          />
        </SplitPanel>
      </SplitGroup>
      )}
    </div>
  );
}
