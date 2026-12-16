"use client";

import type { MouseEvent } from "react";
import { Loader2, Play, RotateCw } from "lucide-react";
import { usePipelineRun } from "@/components/signal/PipelineRunProvider";
import { Button } from "@/components/signal/ui";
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
      return done ? "Qualify again" : "Qualify";
    case "people":
      return done ? "Find people again" : "Find people";
    case "research":
      return done ? "Research again" : "Research";
    case "outreach":
      return done ? "Redraft outreach" : "Draft outreach";
    case "apply":
      return done ? "Analyze resume again" : "Analyze resume";
    case "documents":
      return done ? "Tailor resume again" : "Tailor resume";
    case "apply_assist":
      return done ? "Prepare application again" : "Prepare application";
    default:
      return done ? "Run again" : "Run";
  }
}

/** Activity-log line when a stage starts. */
function startMessage(step: RunnableStage): string {
  switch (step) {
    case "qualify":
      return "Qualifying this role…";
    case "people":
      return "Finding people…";
    case "research":
      return "Researching contacts…";
    case "outreach":
      return "Drafting outreach…";
    case "apply":
      return "Analyzing your resume…";
    case "documents":
      return "Tailoring your resume…";
    case "apply_assist":
      return "Preparing the application…";
    default:
      return "Starting…";
  }
}

function count(n: number, one: string, many: string) {
  return `${n} ${n === 1 ? one : many}`;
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
  /** Research and draft this person only. Ignores the three-person cap. */
  contactId?: string;
  contactName?: string;
  /** Replaces the default stage label. */
  label?: string;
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
  contactId,
  contactName,
  label: labelOverride,
}: Props) {
  const { isRunning, runForJob, startRun, finishRun } = usePipelineRun();
  const anyRunning = isRunning(jobId);
  const jobRun = runForJob(jobId);
  const thisRunning = Boolean(jobRun && jobRun.step === step);
  const busy = thisRunning;
  const label = labelOverride ?? runLabelForStage(step, done);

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
    onLog(contactName ? `Researching and drafting for ${contactName}…` : startMessage(step));
    // SSE errors are logged as they arrive; don't log them a second time from the catch below.
    let streamErrorLogged = false;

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
                ? "Using your default resumes."
                : labels[0] === "__all__"
                  ? "Using all of your resumes."
                  : `Using ${labels.join(", ")}.`,
            );
          }
          const opts = contactId
            ? {
                run_people: false,
                run_research: true,
                run_outreach: true,
                run_resume: false,
                auto_approve: true,
                contact_id: contactId,
              }
            : {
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
              streamErrorLogged = true;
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
          onLog(`Qualify failed: ${result.error}`);
        } else {
          const s = result.score ?? result.machine_summary?.score;
          const d = result.machine_summary?.final_decision ?? result.triage;
          onLog(
            s != null
              ? `Qualified: ${s} of 5${d ? ` · ${d}` : ""}`
              : `Qualified${d ? ` · ${d}` : ". Evaluation saved."}`,
          );
        }
      } else if (step === "documents") {
        // The tailored resume (what applications upload) runs on the server; wait for it.
        await api.prepareApplyResume(jobId);
        for (;;) {
          await new Promise((r) => window.setTimeout(r, 3000));
          const s = await api.pathARewriteStatus(jobId);
          if (s.status === "running") continue;
          if (s.status === "error") throw new Error(s.error || "Resume tailoring failed");
          break;
        }
        onLog("Tailored resume ready");
      } else if (step === "apply_assist") {
        onLog("Reading the application form…");
        const scraped = await api.applyAssistScrapeForm(jobId, { headless: true });
        const questions = scraped.questions || [];
        if (!questions.length) {
          onLog(
            "No form questions found, so Apply stays pending. Open the application in Jobs to read the form and draft answers.",
          );
        } else {
          onLog(`Found ${count(questions.length, "question", "questions")}. Drafting answers…`);
          await api.applyAssistDraft(jobId, questions);
          onLog(`Drafted ${count(questions.length, "answer", "answers")} from the form`);
        }
        onLog("Writing interview prep…");
        const prep = await api.interviewPrep(jobId);
        onLog(`Interview prep ready with ${count(prep.likely_questions?.length ?? 0, "question", "questions")}`);
        onLog("Scheduling follow-ups…");
        const fu = await api.seedFollowups(jobId, { force: false });
        const n = fu.followups?.items?.length ?? 0;
        onLog(
          fu.seeded === false
            ? `${count(n, "follow-up", "follow-ups")} already scheduled`
            : `${count(n, "follow-up draft", "follow-up drafts")} scheduled`,
        );
        if (!questions.length) {
          onLog("Apply stays pending until the form answers are drafted.");
        }
      }
      onRefresh();
    } catch (err) {
      if (!streamErrorLogged) onLog(err instanceof Error ? err.message : String(err));
    } finally {
      finishRun(jobId);
    }
  };

  const icon = busy ? (
    <Loader2 className="h-3.5 w-3.5 animate-spin" />
  ) : done ? (
    <RotateCw className="h-3.5 w-3.5" />
  ) : (
    <Play className="h-3 w-3 fill-current" />
  );

  if (compact) {
    return (
      <button
        type="button"
        title={busy ? "Running…" : label}
        aria-label={busy ? `${label} (running)` : label}
        disabled={anyRunning}
        onClick={run}
        className={cn(
          "inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border outline-none transition",
          "border-slate-200/80 bg-white/70 text-sky-700 hover:border-sky-300 hover:bg-sky-50",
          "dark:border-white/10 dark:bg-white/[0.04] dark:text-sky-300 dark:hover:border-sky-400/40 dark:hover:bg-sky-500/10",
          "focus-visible:ring-2 focus-visible:ring-sky-500/40 disabled:cursor-not-allowed disabled:opacity-50",
          className,
        )}
      >
        {icon}
      </button>
    );
  }

  return (
    <Button variant="subtle" size="sm" disabled={anyRunning} onClick={run} icon={icon} className={className}>
      {busy ? "Running…" : label}
    </Button>
  );
}
