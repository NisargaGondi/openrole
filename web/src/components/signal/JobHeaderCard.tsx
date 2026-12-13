"use client";

import { ExternalLink, Play, XCircle } from "lucide-react";
import { Button } from "@/components/signal/ui";
import type { Job, PipelineState } from "@/lib/types";
import { CompanyLogo } from "@/components/signal/CompanyLogo";
import { VisaTags } from "@/components/signal/VisaTags";
import { ResumeScoreBadge } from "@/components/signal/ResumeScoreBadge";
import { usePipelineRun } from "@/components/signal/PipelineRunProvider";
import {
  describeRemainingSteps,
  hasRemainingSseSteps,
  pipelineCtaLabel,
  remainingPipelineOpts,
  retryPipeline,
  streamPipeline,
} from "@/lib/pipelineStream";
import { cn } from "@/lib/utils";

type Props = {
  job: Job;
  pipeline: PipelineState;
  onRefresh?: () => void;
  onLog?: (msg: string) => void;
  /** Signal home: title + CTAs only. Scores live in Qualify. */
  compact?: boolean;
};

export function JobHeaderCard({ job, pipeline, onRefresh, onLog, compact = false }: Props) {
  const { isRunning, cancelling, startRun, finishRun, requestCancel } = usePipelineRun();
  const running = isRunning(job.id);
  const attempt = job.pipeline_attempt;
  const retryId = attempt?.can_retry ? attempt.id : undefined;

  const scoutScore = job.scout_score;
  const resumeScore = job.resume_score;
  const displayScore = resumeScore ?? scoutScore;
  const loc = job.locations?.join(" · ");

  const remaining = remainingPipelineOpts(pipeline, true);
  const remainingLabel = describeRemainingSteps(pipeline, true);
  const allComplete = !remaining;
  const canStream = hasRemainingSseSteps(remaining);
  const qualifyPending = pipeline.qualify !== "done";
  const applyAssistOnly =
    Boolean(remaining) &&
    !canStream &&
    !qualifyPending &&
    pipeline.apply_assist != null &&
    pipeline.apply_assist !== "done";
  const qualifyOnly = Boolean(remaining) && !canStream && qualifyPending;

  const retryPreparation = async () => {
    if (running || !retryId) return;
    startRun({
      jobId: job.id,
      step: attempt?.step ?? "pipeline",
      company: job.company ?? undefined,
      role: job.title ?? undefined,
    });
    try {
      await retryPipeline(job.id, retryId, (ev) => {
        if ("message" in ev) onLog?.(ev.message);
      });
    } catch (error) {
      onLog?.(error instanceof Error ? error.message : "Could not retry preparation.");
    } finally {
      finishRun(job.id);
      onRefresh?.();
    }
  };

  const runFullPipeline = () => {
    if (running) return;
    if (!remaining) {
      onLog?.("All pipeline steps are already complete for this role.");
      return;
    }
    if (!canStream) {
      if (applyAssistOnly) {
        onLog?.(
          "People, outreach and resume are done. Finish the application draft from Apply or the Application view in Jobs.",
        );
        return;
      }
      onLog?.("Qualify this role first, then continue the pipeline.");
      return;
    }
    startRun({
      jobId: job.id,
      step: "pipeline",
      company: job.company ?? undefined,
      role: job.title ?? undefined,
    });
    onLog?.(`Starting: ${remainingLabel}`);
    const close = streamPipeline(job.id, remaining, (ev) => {
      if (ev.type === "log" || ev.type === "start") onLog?.(ev.message);
      if (ev.type === "cancelling") onLog?.(ev.message);
      if (ev.type === "done") {
        onLog?.(ev.message);
        finishRun(job.id);
        onRefresh?.();
        close();
      }
      if (ev.type === "cancelled") {
        onLog?.(ev.message);
        finishRun(job.id);
        onRefresh?.();
        close();
      }
      if (ev.type === "error") {
        onLog?.(ev.message);
        finishRun(job.id);
        close();
      }
    });
  };

  const cancelPipeline = () => {
    requestCancel(job.id).then((ok) => {
      if (ok) onLog?.("Cancel requested. Stopping after the current step…");
      else onLog?.("Couldn't cancel. The run is still going, so try again.");
    });
  };

  const runButtonLabel = pipelineCtaLabel(pipeline, true);

  return (
    <div className={cn("glass rounded-2xl", compact ? "p-3" : "p-3 md:p-4")}>
      <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <CompanyLogo domain={job.company_domain} company={job.company} size={compact ? 40 : 48} />
          <div className="min-w-0">
            <h1
              className="text-lg leading-snug [overflow-wrap:anywhere] font-semibold text-heading md:text-xl"
              title={[job.title, job.company].filter(Boolean).join(" · ")}
            >
              {job.title}
              {job.company ? (
                <span className="font-medium text-muted"> · {job.company}</span>
              ) : null}
            </h1>
            <p className="mt-0.5 [overflow-wrap:anywhere] text-sm text-muted" title={job.locations?.join("; ") || undefined}>
              {[loc, job.status_label].filter(Boolean).join(" · ")}
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <VisaTags visa={job.visa} size="sm" />
              {!compact ? <ResumeScoreBadge job={job} /> : null}
            </div>
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {job.source_url ? (
            <a
              href={job.source_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex h-8 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg border border-slate-200/80 bg-white/60 px-3 text-xs font-semibold text-slate-700 outline-none transition hover:border-slate-300 hover:bg-white/90 hover:text-slate-900 dark:hover:text-white focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:border-white/10 dark:bg-white/[0.04] dark:text-slate-200 dark:hover:border-white/20 dark:hover:bg-white/[0.08]"
            >
              <ExternalLink className="h-3.5 w-3.5" aria-hidden /> View posting
            </a>
          ) : null}
          {running ? (
            <Button
              variant="danger"
              onClick={cancelPipeline}
              loading={cancelling}
              icon={<XCircle className="h-3.5 w-3.5" aria-hidden />}
            >
              {cancelling ? "Cancelling…" : "Cancel"}
            </Button>
          ) : (
            <Button
              variant="primary"
              onClick={retryId ? retryPreparation : runFullPipeline}
              disabled={!retryId && (allComplete || qualifyOnly)}
              icon={<Play className="h-3.5 w-3.5 fill-current" aria-hidden />}
              title={!retryId && qualifyOnly ? "Qualify this role first" : undefined}
            >
              {retryId ? "Retry preparation" : runButtonLabel}
            </Button>
          )}
        </div>
      </div>

      {!compact && displayScore != null ? (
        <div className="mt-3 space-y-1.5 border-t border-slate-200/70 pt-3 dark:border-slate-700/60">
          <div className="flex flex-wrap items-baseline gap-4">
            {resumeScore != null ? (
              <div className="flex items-baseline gap-1.5">
                <span className="text-xl font-semibold tabular-nums text-sky-700 dark:text-sky-300">{resumeScore}</span>
                <span className="text-xs font-medium text-muted">Resume match of 100</span>
              </div>
            ) : null}
            {scoutScore != null ? (
              <div className="flex items-baseline gap-1.5">
                <span
                  className={
                    resumeScore != null
                      ? "text-sm font-semibold tabular-nums text-muted"
                      : "text-xl font-semibold tabular-nums text-sky-700 dark:text-sky-300"
                  }
                >
                  {scoutScore}
                </span>
                <span className="text-xs font-medium text-muted">Fit of 100</span>
              </div>
            ) : null}
          </div>
          <div className="h-1.5 min-w-0 overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
            <div
              className="h-full rounded-full bg-gradient-to-r from-sky-500 to-emerald-500"
              style={{ width: `${Math.min(100, Math.max(0, displayScore))}%` }}
            />
          </div>
          {job.jd_missing ? (
            <p className="text-[11px] text-amber-700 dark:text-amber-300">
              No job description from the source, so this score is from the title only and Autopilot skips it.{" "}
              {job.source_url ? (
                <a href={job.source_url} target="_blank" rel="noreferrer" className="underline">
                  Read it on the posting
                </a>
              ) : null}
            </p>
          ) : null}
          {job.fit_reject_reason ? (
            <p className="text-[11px] text-amber-700 dark:text-amber-300">Not a fit: {job.fit_reject_reason}</p>
          ) : job.fit_reasons?.length ? (
            <p className="text-[11px] text-muted">Why it fits: {job.fit_reasons.join(" · ")}</p>
          ) : null}
          {job.shortlist && job.shortlist.status !== "shortlist" ? (
            <p className="text-[11px] text-amber-700 dark:text-amber-300">
              Held for review · {job.shortlist.evidence
                .filter((item) => item.status !== "shortlist")
                .slice(0, 2)
                .map((item) => item.reason)
                .join(" · ")}
            </p>
          ) : null}
          <p className="text-[11px] text-muted">Qualify uses a five-point scale.</p>
        </div>
      ) : null}
      {!running && (attempt?.status === "interrupted" || retryId) && (
        <p role="status" className="mt-2 text-xs text-amber-700 dark:text-amber-300">
          {retryId
            ? "Preparation stopped. Retry to pick up from the work already saved."
            : "Preparation was interrupted. Check the saved work and run the unfinished step."}
        </p>
      )}
    </div>
  );
}
