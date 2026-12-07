"use client";

import type { MouseEvent } from "react";
import { Loader2, Play, RefreshCw } from "lucide-react";
import { usePipelineRun } from "@/components/signal/PipelineRunProvider";
import { api } from "@/lib/api";
import type { StageRunKey } from "@/lib/jobArtifacts";
import { pipelineOptsForStep, streamPipeline } from "@/lib/pipelineStream";
import { cn } from "@/lib/utils";

/** Stages that can be run / re-run from Signal summaries and Jobs. */
export type RunnableStage = StageRunKey;

const SSE_STEPS = new Set(["people", "research", "outreach", "apply"]);

export function isRunnableStage(step: string): step is RunnableStage {
  return [
    "qualify",
    "people",
    "research",
    "outreach",
    "apply",
    "apply_assist",
    "documents",
  ].includes(step);
}

export function runLabelForStage(step: RunnableStage, done: boolean): string {
  switch (step) {
    case "qualify":
      return done ? "Re-evaluate" : "Evaluate";
    case "people":
      return done ? "Re-find people" : "Find people";
    case "research":
      return done ? "Re-research" : "Research";
    case "outreach":
      return done ? "Re-draft" : "Draft outreach";
    case "apply":
      return done ? "Re-analyze" : "Analyze resume";
    case "documents":
      return done ? "Regenerate CV" : "Generate CV";
    case "apply_assist":
      return done ? "Re-run prep" : "Run apply prep";
    default:
      return done ? "Re-run" : "Run";
  }
}

type Props = {
  jobId: string;
  step: RunnableStage;
  done: boolean;
  company?: string | null;
  /** Job title for the pipeline status chip. */
  role?: string | null;
  /** Prefer Playwright liveness for LinkedIn etc. */
  sourceUrl?: string | null;
  /** When step is `apply`, which resumes to analyze (`__all__` or labels). */
  resumeLabels?: string[];
  onLog: (msg: string) => void;
  onRefresh: () => void;
  /** Icon-only (job card chips). */
  compact?: boolean;
  className?: string;
};

export function StageRunButton({
  jobId,
  step,
  done,
  company,
  role,
  sourceUrl,
  resumeLabels,
  onLog,
  onRefresh,
  compact = false,
  className,
}: Props) {
  const { isRunning, runForJob, startRun, finishRun } = usePipelineRun();
  const anyRunning = isRunning(jobId);
  const jobRun = runForJob(jobId);
  const thisRunning = Boolean(jobRun && jobRun.step === step);
  const busy = thisRunning;
  const label = runLabelForStage(step, done);

  const run = async (e: MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (anyRunning) {
      onLog("A pipeline step is already running for this role.");
      return;
    }

    startRun({
      jobId,
      step,
      company: company ?? undefined,
      role: role ?? undefined,
    });
    onLog(`Starting ${label.toLowerCase()}…`);

    try {
      if (SSE_STEPS.has(step)) {
        await new Promise<void>((resolve, reject) => {
          const labels =
            step === "apply"
              ? resumeLabels?.length
                ? resumeLabels
                : undefined
              : undefined;
          if (step === "apply") {
            onLog(
              !labels
                ? "Analyzing default resumes (ML / SDE / AISec)…"
                : labels[0] === "__all__"
                  ? "Analyzing all resumes…"
                  : `Analyzing: ${labels.join(", ")}…`,
            );
          }
          const opts = {
            ...pipelineOptsForStep(step),
            auto_approve: true,
            ...(labels ? { resume_labels: labels } : {}),
          };
          const close = streamPipeline(jobId, opts, (ev) => {
            if (ev.type === "log" || ev.type === "start" || ev.type === "cancelling") {
              onLog(ev.message);
            }
            if (ev.type === "done") {
              onLog(ev.message);
              close();
              resolve();
            }
            if (ev.type === "cancelled") {
              onLog(ev.message);
              close();
              resolve();
            }
            if (ev.type === "error") {
              onLog(ev.message);
              close();
              reject(new Error(ev.message));
            }
          });
        });
      } else if (step === "qualify") {
        const preferBrowser =
          (sourceUrl || "").toLowerCase().includes("linkedin.com");
        const result = await api.evaluateJob(jobId, {
          run_liveness_first: true,
          use_browser: preferBrowser ? true : undefined,
        });
        if (result.error) {
          onLog(`Evaluate failed: ${result.error}`);
        } else {
          const s = result.score ?? result.machine_summary?.score;
          const d = result.machine_summary?.final_decision ?? result.triage;
          onLog(
            s != null
              ? `Qualified: ${s}/5 · ${d ?? "done"}`
              : `Qualified · ${d ?? "evaluation saved"}`,
          );
        }
      } else if (step === "documents") {
        await api.tailorPdf(jobId);
        onLog("Tailored CV ready");
      } else if (step === "apply_assist") {
        onLog("Scraping live ATS application form…");
        const scraped = await api.applyAssistScrapeForm(jobId, { headless: true });
        const questions = scraped.questions || [];
        if (!questions.length) {
          onLog(
            "No form questions found — Apply stays pending. Open Application in Jobs: Scrape ATS form, then Draft.",
          );
        } else {
          onLog(`Scraped ${questions.length} question(s) — drafting answers…`);
          await api.applyAssistDraft(jobId, questions);
          onLog(`Drafted ${questions.length} answer(s) from live form`);
        }
        onLog("Generating interview prep…");
        const prep = await api.interviewPrep(jobId);
        onLog(
          `Interview prep ready · ${prep.likely_questions?.length ?? 0} questions`,
        );
        onLog("Seeding follow-up cadence…");
        const fu = await api.seedFollowups(jobId, { force: false });
        const n = fu.followups?.items?.length ?? 0;
        onLog(
          fu.seeded === false
            ? `Follow-ups already present (${n})`
            : `Seeded ${n} follow-up draft(s)`,
        );
        if (!questions.length) {
          onLog("Apply stage incomplete until form answers are drafted.");
        }
      }
      onRefresh();
    } catch (err) {
      onLog(String(err));
    } finally {
      finishRun(jobId);
    }
  };

  if (compact) {
    return (
      <button
        type="button"
        title={label}
        aria-label={label}
        disabled={anyRunning}
        onClick={run}
        className={cn(
          "inline-flex h-5 w-5 items-center justify-center rounded-full border border-indigo-200 bg-white text-indigo-600 transition hover:bg-indigo-50 disabled:opacity-50 dark:border-indigo-500/40 dark:bg-slate-900",
          className,
        )}
      >
        {busy ? (
          <Loader2 className="h-3 w-3 animate-spin" />
        ) : done ? (
          <RefreshCw className="h-2.5 w-2.5" />
        ) : (
          <Play className="h-2.5 w-2.5 fill-current" />
        )}
      </button>
    );
  }

  return (
    <button
      type="button"
      disabled={anyRunning}
      onClick={run}
      className={cn(
        "inline-flex shrink-0 items-center gap-1 rounded-full bg-indigo-600 px-2.5 py-1 text-[10px] font-bold text-white shadow-sm hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60",
        className,
      )}
    >
      {busy ? (
        <Loader2 className="h-3 w-3 animate-spin" />
      ) : done ? (
        <RefreshCw className="h-3 w-3" />
      ) : (
        <Play className="h-3 w-3 fill-current" />
      )}
      {busy ? "Running…" : label}
    </button>
  );
}
