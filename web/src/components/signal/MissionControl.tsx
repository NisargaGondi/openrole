"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ActivityFeed } from "@/components/signal/ActivityFeed";
import { AutopilotBar } from "@/components/signal/AutopilotBar";
import { TodayBar } from "@/components/signal/TodayBar";
import { JobHeaderCard } from "@/components/signal/JobHeaderCard";
import { NextActionBanner } from "@/components/signal/NextActionBanner";
import { PipelineRail } from "@/components/signal/PipelineRail";
import { SignalCenterPanel } from "@/components/signal/SignalCenterPanel";
import { SplitGroup, SplitHandle, SplitPanel } from "@/components/signal/SplitLayout";
import { api } from "@/lib/api";
import { usePipelineRun } from "@/components/signal/PipelineRunProvider";
import { loadSession, saveSession, sessionFromSearchParams } from "@/lib/session";
import { loadLiveUpdatePrefs } from "@/lib/uiPrefs";
import { useNarrow } from "@/lib/useNarrow";
import { useVisibleInterval } from "@/lib/useVisibleInterval";
import type { ActivityLine, Job, JobDetail } from "@/lib/types";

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
  const [pollActivity, setPollActivity] = useState(false);
  const { isRunning } = usePipelineRun();
  const running = isRunning(selectedId ?? undefined);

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
    try {
      const { lines } = await api.activity();
      setActivity(lines);
    } catch {
      /* offline */
    }
  }, []);

  const loadJobs = useCallback(async (opts?: { quiet?: boolean }) => {
    if (!opts?.quiet) setLoading(true);
    try {
      const { jobs: list } = await api.jobs();
      setJobs(list);
      setError(null);
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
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
    setPollActivity(loadLiveUpdatePrefs().pollActivity);
    void loadJobs();
    void refreshActivity();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- intentional cold-load only
  }, []);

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
    return <p className="py-16 text-center text-sm text-muted">Loading…</p>;
  }

  if (error && !jobs.length) {
    return (
      <div className="glass mx-auto max-w-md rounded-2xl p-6 text-center">
        <h2 className="text-lg font-semibold text-heading">Can&apos;t reach the API</h2>
        <p className="mt-1.5 text-sm text-red-600">{error}</p>
        <p className="mt-2 text-xs text-muted">Start the backend, then refresh this page.</p>
        <button
          type="button"
          onClick={() => void loadJobs()}
          className="btn-primary mt-5 inline-flex text-sm"
        >
          Retry
        </button>
      </div>
    );
  }

  if (!jobs.length) {
    return (
      <div className="glass mx-auto max-w-md rounded-2xl p-6 text-center">
        <h2 className="text-lg font-semibold text-heading">Start with one role</h2>
        <p className="mt-1.5 text-sm text-muted">
          Scout ~5 matches, or paste a posting. Then we show the next step.
        </p>
        <div className="mt-5 flex flex-wrap justify-center gap-2">
          <a href="/scout" className="btn-primary inline-flex text-sm">
            Open Scout
          </a>
          <a
            href="/scout?mode=manual"
            className="inline-flex rounded-full border border-slate-200 px-3 py-1.5 text-sm font-medium text-heading dark:border-slate-600"
          >
            Paste a posting
          </a>
        </div>
      </div>
    );
  }

  const job =
    detail?.job ??
    (selectedId ? jobs.find((j) => j.id === selectedId) : undefined);

  if (!job) {
    return <p className="py-16 text-center text-sm text-muted">Loading role…</p>;
  }

  return (
    <div className="signal-page">
      {error && <div className="mb-2 shrink-0 rounded-xl bg-red-50 px-4 py-2 text-sm text-red-700">{error}</div>}

      <div className="mb-2 shrink-0 space-y-2">
        <TodayBar />
        <AutopilotBar onQueued={appendLocalLog} />
        {jobs.length > 1 ? (
          <div className="flex items-center gap-2 px-0.5">
            <label htmlFor="signal-job-switcher" className="shrink-0 text-[11px] font-semibold text-muted">
              Role
            </label>
            <select
              id="signal-job-switcher"
              value={selectedId ?? job.id}
              onChange={(e) => {
                const id = e.target.value;
                setSelectedId(id);
                persist(id, activeStep);
              }}
              className="min-w-0 flex-1 rounded-xl border border-slate-200 bg-white/80 px-2.5 py-1.5 text-xs font-medium text-heading dark:border-slate-600 dark:bg-slate-900"
            >
              {jobs.map((j) => (
                <option key={j.id} value={j.id}>
                  {(j.company || "Company") + " — " + (j.title || "Role")}
                </option>
              ))}
            </select>
          </div>
        ) : null}
        <JobHeaderCard
          job={job}
          pipeline={detail?.pipeline ?? { people: "pending", research: "pending", outreach: "pending", apply: "pending" }}
          onRefresh={() => selectedId && loadDetail(selectedId)}
          onLog={appendLocalLog}
          compact
        />
        <NextActionBanner pipeline={detail?.pipeline} jobId={job.id} onStepClick={setStep} />
      </div>

      <SplitGroup
        id="signal-main-v4"
        orientation={narrow ? "vertical" : "horizontal"}
        className="min-h-0 flex-1"
      >
        <SplitPanel
          id="signal-rail"
          defaultSize={narrow ? 18 : 16}
          minSize={narrow ? 12 : 12}
          maxSize={narrow ? 28 : 26}
        >
          {detail && (
            <PipelineRail pipeline={detail.pipeline} activeStep={activeStep} onStepClick={setStep} fillHeight />
          )}
        </SplitPanel>
        <SplitHandle />
        <SplitPanel id="signal-center" defaultSize={narrow ? 55 : 64} minSize={narrow ? 30 : 40}>
          {detail && (
            <SignalCenterPanel
              detail={detail}
              activeStep={activeStep}
              onRefresh={() => selectedId && loadDetail(selectedId)}
              onLog={appendLocalLog}
              onStepDone={setStep}
            />
          )}
        </SplitPanel>
        <SplitHandle />
        <SplitPanel
          id="signal-activity"
          defaultSize={narrow ? 27 : 20}
          minSize={narrow ? 16 : 14}
          maxSize={narrow ? 40 : 32}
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
    </div>
  );
}
