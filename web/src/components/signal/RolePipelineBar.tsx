"use client";

import { useState } from "react";
import { CheckCircle2, Pause, Play, RotateCcw, ShieldAlert } from "lucide-react";
import { applicationProgress } from "@/lib/jobArtifacts";
import { api } from "@/lib/api";
import { Badge, Button } from "@/components/signal/ui";
import { usePipelineRun } from "@/components/signal/PipelineRunProvider";
import {
  describeRemainingSteps,
  hasRemainingSseSteps,
  pipelineCtaLabel,
  remainingPipelineOpts,
  streamPipeline,
  type PipelineStreamOpts,
} from "@/lib/pipelineStream";
import type { Job, PipelineState, RoleReadiness } from "@/lib/types";
import { cn } from "@/lib/utils";

const STAGE_TONE: Record<RoleReadiness["stage"], "neutral" | "info" | "success" | "warn" | "danger"> = {
  found: "neutral",
  qualified: "neutral",
  dealbreaker: "danger",
  closed: "danger",
  preparing: "info",
  paused: "warn",
  needs_attention: "warn",
  ready: "success",
  submit_unconfirmed: "warn",
  applied: "success",
  archived: "neutral",
};

type ControlArgs = {
  job: Job;
  pipeline: PipelineState;
  onRefresh?: () => void;
  onLog?: (msg: string) => void;
};

/** Start, continue or pause a role's pipeline. One code path for every screen. */
export function usePipelineControl({ job, pipeline, onRefresh, onLog }: ControlArgs) {
  const { isRunning, isCancelling, startRun, finishRun, requestCancel } = usePipelineRun();
  const running = isRunning(job.id) || job.readiness?.stage === "preparing";
  const remaining = remainingPipelineOpts(pipeline, true);
  const canRun = hasRemainingSseSteps(remaining);
  const paused = job.readiness?.stage === "paused";

  const run = (extra?: Partial<PipelineStreamOpts>) => {
    if (running || !remaining || !canRun) return;
    const opts = { ...remaining, ...extra };
    startRun({ jobId: job.id, step: "pipeline", company: job.company ?? undefined, role: job.title ?? undefined });
    onLog?.(`Starting: ${describeRemainingSteps(pipeline, true)}`);
    const close = streamPipeline(job.id, opts, (ev) => {
      if (ev.type === "log" || ev.type === "start" || ev.type === "cancelling") onLog?.(ev.message);
      if (ev.type === "done" || ev.type === "cancelled" || ev.type === "error") {
        onLog?.(ev.message);
        finishRun(job.id);
        onRefresh?.();
        close();
      }
    });
  };

  const pause = () =>
    requestCancel(job.id).then((ok) => {
      onLog?.(ok ? "Pausing after the current step. Finished steps are kept." : "Couldn't pause. Try again.");
    });

  return {
    running,
    cancelling: isCancelling(job.id),
    canRun,
    label: paused ? "Continue" : pipelineCtaLabel(pipeline, true),
    run,
    pause,
  };
}

type Props = ControlArgs & {
  /** Open a view of the role page (Jobs); used for "Open Apply". */
  onOpenView?: (view: string) => void;
  className?: string;
};

/**
 * Where this role stands, what is still missing, and the one thing to do next.
 * Mirrors the stage table in docs/pipeline-stages.md.
 */
export function RolePipelineBar({ job, pipeline, onRefresh, onLog, onOpenView, className }: Props) {
  const r = job.readiness;
  const control = usePipelineControl({ job, pipeline, onRefresh, onLog });
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (!r) return null;

  const stage = control.running ? "preparing" : r.stage;
  const progress = stage === "applied" ? applicationProgress(job) : null;
  const label = control.running ? "Preparing" : progress === "complete" ? "Application complete" : r.label;
  const next = control.running ? "The pipeline is running. Pause any time: finished steps are kept."
    : progress === "hold" ? job.application_review?.reason
    : progress === "reach_out" && job.recommended_contact
      ? "Reach out to " + job.recommended_contact.name + " by " + (job.recommended_contact.channel === "email" ? "email." : "LinkedIn.")
    : progress === "reach_out" ? "Review the contacts before reaching out. Record your message after sending."
    : progress === "complete" ? "Applied and reached out. Track replies and follow-ups."
    : r.next;
  const stillNeeded = ["found", "qualified", "paused"].includes(stage) ? r.blockers : [];

  const settle = async (outcome: "applied" | "not_submitted") => {
    setBusy(outcome);
    setError(null);
    try {
      await api.resolveSubmission(job.id, outcome);
      onRefresh?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save that.");
    } finally {
      setBusy(null);
    }
  };

  let actions: React.ReactNode = null;
  if (control.running) {
    actions = (
      <Button
        variant="danger"
        onClick={control.pause}
        loading={control.cancelling}
        icon={<Pause className="h-3.5 w-3.5" aria-hidden />}
      >
        {control.cancelling ? "Pausing…" : "Pause"}
      </Button>
    );
  } else if (stage === "submit_unconfirmed") {
    actions = (
      <>
        <Button
          variant="primary"
          loading={busy === "applied"}
          onClick={() => settle("applied")}
          icon={<CheckCircle2 className="h-3.5 w-3.5" aria-hidden />}
        >
          It went through
        </Button>
        <Button
          variant="secondary"
          loading={busy === "not_submitted"}
          onClick={() => settle("not_submitted")}
          icon={<RotateCcw className="h-3.5 w-3.5" aria-hidden />}
          title="Allows OpenRole to try submitting again"
        >
          It didn&apos;t
        </Button>
      </>
    );
  } else if (stage === "dealbreaker" || stage === "closed") {
    actions = control.canRun ? (
      <Button
        variant="secondary"
        onClick={() => control.run({ override_hard_stops: true })}
        icon={<ShieldAlert className="h-3.5 w-3.5" aria-hidden />}
        title="Prepares this role even though Qualify flagged it. Saved on the role."
      >
        Continue anyway
      </Button>
    ) : null;
  } else if (progress === "reach_out" && onOpenView) {
    actions = (
      <Button variant="primary" onClick={() => onOpenView("people")}>
        People and outreach
      </Button>
    );
  } else if (stage === "ready") {
    actions = onOpenView ? (
      <Button variant="primary" onClick={() => onOpenView("application")}>
        Open Apply
      </Button>
    ) : null;
  } else if (stage !== "applied" && stage !== "archived" && control.canRun) {
    actions = (
      <Button
        variant="primary"
        onClick={() => control.run()}
        icon={<Play className="h-3.5 w-3.5 fill-current" aria-hidden />}
      >
        {control.label}
      </Button>
    );
  }

  return (
    <div className={cn("glass flex flex-col gap-2 rounded-2xl px-3 py-2.5 sm:flex-row sm:items-center", className)}>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={STAGE_TONE[stage]}>{label}</Badge>
          {r.dealbreaker_override && stage !== "applied" ? (
            <Badge tone="neutral" title="You chose to continue past a dealbreaker">
              Dealbreaker overridden
            </Badge>
          ) : null}
        </div>
        <p className="mt-1 text-xs text-heading [overflow-wrap:anywhere]">
          {stage === "dealbreaker" && r.dealbreakers[0] ? `${r.dealbreakers[0]}. ` : ""}
          {next}
        </p>
        {stage === "submit_unconfirmed" && r.submission?.note ? (
          <p className="mt-0.5 text-[11px] text-muted [overflow-wrap:anywhere]">{r.submission.note}</p>
        ) : null}
        {stillNeeded.length ? (
          <p className="mt-0.5 text-[11px] text-muted">Still needed: {stillNeeded.join(" · ")}</p>
        ) : null}
        {error ? (
          <p role="alert" className="mt-0.5 text-[11px] text-rose-600 dark:text-rose-300">
            {error}
          </p>
        ) : null}
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}
