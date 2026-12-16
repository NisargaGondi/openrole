"use client";

import Link from "next/link";
import { CheckCircle2, Circle } from "lucide-react";
import { StageRunButton, type RunnableStage } from "@/components/signal/StageRunButton";
import { ResumeAnalyzeButton } from "@/components/signal/ResumeAnalyzeButton";
import { Badge } from "@/components/signal/ui";
import type { Job, JobDetail } from "@/lib/types";
import { displaySteps, jobsHref, type JobArtifactKey } from "@/lib/jobArtifacts";
import { cn } from "@/lib/utils";

const STEP_TO_ARTIFACT: Record<string, JobArtifactKey> = {
  qualify: "qualify",
  people: "people",
  research: "people",
  outreach: "outreach",
  apply: "resume",
  apply_assist: "application",
  role: "role",
};

const LIVENESS: Record<string, string> = {
  active: "Posting live",
  expired: "Posting closed",
  uncertain: "Status unclear",
};

function qualifyScore(job: Job): number | null {
  const score = job.evaluation?.score ?? job.evaluation?.machine_summary?.score;
  return typeof score === "number" ? score : null;
}

function scoreTone(score: number) {
  return score >= 4 ? "success" : score >= 3.5 ? "warn" : "neutral";
}

function formatScore(score: number) {
  return Number.isInteger(score) ? String(score) : score.toFixed(1);
}

function summaryForStep(step: string, detail: JobDetail): string {
  const job = detail.job;
  const researched = detail.contacts.filter((c) => c.has_research).length;
  switch (step) {
    case "qualify": {
      const score = qualifyScore(job);
      const live = job.liveness?.status ? LIVENESS[job.liveness.status] : undefined;
      // The score itself is shown as a badge next to the label.
      if (score != null) return live ?? `Scored ${formatScore(score)} of 5`;
      return ["Not scored yet", live].filter(Boolean).join(" · ");
    }
    case "people":
      return detail.contacts.length
        ? `${detail.contacts.length} ${detail.contacts.length === 1 ? "contact" : "contacts"} · ${researched} researched`
        : "No contacts yet";
    case "research":
      return detail.contacts.length ? `${researched} of ${detail.contacts.length} researched` : "Find people first";
    case "outreach":
      if (job.application_review?.paused) return job.application_review.label;
      if (job.outreach_sent) return "Outreach recorded";
      return detail.draft_count
        ? `${detail.draft_count} ${detail.draft_count === 1 ? "draft" : "drafts"} ready to review`
        : "No drafts yet";
    case "apply": {
      // Same rule as the pipeline: done only once the tailored resume exists.
      const tailored = job.readiness?.resume;
      if (tailored === "done") return "Tailored resume ready";
      if (tailored === "needs_review") return "Tailored resume needs review";
      const hasResume = Boolean(job.resume_score != null || job.resume_report || job.resume_analyses);
      return hasResume ? "Resume scored · not tailored yet" : "Not analyzed yet";
    }
    case "apply_assist": {
      if (job.readiness?.stage === "applied") return "Applied";
      const draft = Boolean(job.application_draft);
      const prep = Boolean(job.interview_prep?.generated_at || job.interview_prep?.markdown);
      const fu = Boolean(job.followups?.items?.length);
      return [
        draft ? "Answers drafted" : "No answers yet",
        prep ? "Prep ready" : null,
        fu ? "Follow-ups ready" : null,
      ]
        .filter(Boolean)
        .join(" · ");
    }
    case "role":
      return job.description ? "Description loaded" : "No description";
    default:
      return "Open Jobs for details";
  }
}

const SUMMARY_ROWS: { step: RunnableStage; label: string; doneKey: string }[] = [
  { step: "qualify", label: "Qualify", doneKey: "qualify" },
  { step: "apply", label: "Resume", doneKey: "apply" },
  { step: "apply_assist", label: "Apply", doneKey: "apply_assist" },
  { step: "people", label: "People", doneKey: "people" },
  { step: "research", label: "Research", doneKey: "research" },
  { step: "outreach", label: "Outreach", doneKey: "outreach" },
];

type Props = {
  detail: JobDetail;
  activeStep: string;
  onStepClick?: (step: string) => void;
  onRefresh: () => void;
  onLog: (msg: string) => void;
};

export function StageSummaryStrip({ detail, activeStep, onStepClick, onRefresh, onLog }: Props) {
  const artifact = STEP_TO_ARTIFACT[activeStep] ?? "people";
  const href = jobsHref(detail.job.id, artifact);
  const job = detail.job;
  const score = qualifyScore(job);
  const steps = displaySteps(job, detail.pipeline);

  return (
    <div className="@container flex min-h-0 shrink-0 flex-col border-t border-slate-200/60 px-4 py-3 dark:border-white/[0.07]">
      <div className="mb-2.5 flex items-center justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-heading">Stage summaries</h3>
          <p className="truncate text-xs text-muted">Run any stage here. Full results open in Jobs.</p>
        </div>
        <Link
          href={href}
          className={cn(
            "inline-flex h-7 shrink-0 items-center rounded-lg border px-2.5 text-[11px] font-semibold outline-none transition",
            "border-slate-200/80 bg-white/60 text-slate-700 hover:border-slate-300 hover:bg-white/90",
            "dark:border-white/10 dark:bg-white/[0.04] dark:text-slate-200 dark:hover:border-white/20 dark:hover:bg-white/[0.08]",
            "focus-visible:ring-2 focus-visible:ring-sky-500/40",
          )}
        >
          Open in Jobs
        </Link>
      </div>

      <div className="grid grid-cols-1 gap-2 @md:grid-cols-2 @lg:grid-cols-3">
        {SUMMARY_ROWS.map(({ step, label, doneKey }) => {
          const done = steps[doneKey] === "done";
          const active = activeStep === step;
          const summary = summaryForStep(step, detail);
          return (
            <div
              key={step}
              className={cn(
                "flex min-w-0 items-center gap-2 rounded-xl border py-1.5 pl-2.5 pr-1.5 transition-colors",
                active
                  ? "border-sky-500/30 bg-sky-500/[0.08] dark:border-sky-400/30 dark:bg-sky-400/10"
                  : "border-slate-200/60 bg-white/40 hover:bg-white/70 dark:border-white/[0.06] dark:bg-white/[0.02] dark:hover:bg-white/[0.05]",
              )}
            >
              <button
                type="button"
                aria-current={active ? "step" : undefined}
                onClick={() => onStepClick?.(step)}
                className="flex min-w-0 flex-1 items-center gap-2 rounded-lg text-left outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40"
              >
                {done ? (
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden />
                ) : (
                  <Circle className="h-4 w-4 shrink-0 text-slate-300 dark:text-slate-600" aria-hidden />
                )}
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5">
                    <span className="truncate text-xs font-semibold text-heading">{label}</span>
                    <span className="sr-only">{done ? "(done)" : "(not done)"}</span>
                    {step === "qualify" && score != null ? (
                      <Badge tone={scoreTone(score)} title={`Score ${formatScore(score)} of 5`} className="h-4 px-1.5 tabular-nums">
                        {formatScore(score)}
                      </Badge>
                    ) : null}
                  </span>
                  <span className="block truncate text-[11px] text-muted" title={summary}>
                    {summary}
                  </span>
                </span>
              </button>
              {step === "apply" ? (
                <ResumeAnalyzeButton
                  jobId={job.id}
                  done={detail.pipeline?.[doneKey] === "done"}
                  company={job.company}
                  role={job.title}
                  sourceUrl={job.source_url}
                  onLog={onLog}
                  onRefresh={onRefresh}
                  compact
                />
              ) : (
                <StageRunButton
                  jobId={job.id}
                  step={step}
                  done={detail.pipeline?.[doneKey] === "done"}
                  company={job.company}
                  role={job.title}
                  sourceUrl={job.source_url}
                  onLog={onLog}
                  onRefresh={onRefresh}
                  compact
                />
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
