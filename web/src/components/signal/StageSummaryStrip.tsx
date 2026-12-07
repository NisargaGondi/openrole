"use client";

import Link from "next/link";
import { ArrowRight, CheckCircle2, Circle } from "lucide-react";
import { StageRunButton, type RunnableStage } from "@/components/signal/StageRunButton";
import { ResumeAnalyzeButton } from "@/components/signal/ResumeAnalyzeButton";
import type { JobDetail } from "@/lib/types";
import { jobsHref, type JobArtifactKey } from "@/lib/jobArtifacts";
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

function summaryForStep(step: string, detail: JobDetail): string {
  const job = detail.job;
  const researched = detail.contacts.filter((c) => c.has_research).length;
  switch (step) {
    case "qualify": {
      const score = job.evaluation?.score ?? job.evaluation?.machine_summary?.score;
      const live = job.liveness?.status ?? "—";
      return score != null ? `Score ${score}/5 · Liveness ${live}` : `Not qualified yet · Liveness ${live}`;
    }
    case "people":
      return detail.contacts.length
        ? `${detail.contacts.length} contacts · ${researched} researched`
        : "No contacts yet — run Find people";
    case "research":
      return detail.contacts.length
        ? `${researched}/${detail.contacts.length} researched`
        : "Run People first";
    case "outreach":
      return detail.draft_count
        ? `${detail.draft_count} outreach drafts`
        : "No drafts yet — run Draft email + LinkedIn";
    case "apply": {
      const hasResume = Boolean(job.resume_score != null || job.resume_report || job.resume_analyses);
      const hasPdf = Boolean(job.documents?.tailored_pdf_path || job.documents?.html_path);
      if (hasResume && hasPdf) return `Resume scored · CV PDF ready`;
      if (hasResume) return `Resume scored · CV PDF pending`;
      return "Resume analysis not run yet";
    }
    case "apply_assist": {
      const draft = Boolean(job.application_draft);
      const prep = Boolean(job.interview_prep?.generated_at || job.interview_prep?.markdown);
      const fu = Boolean(job.followups?.items?.length);
      return [
        draft ? "Form answers drafted" : "Form draft pending",
        prep ? "Interview prep ready" : "Interview prep pending",
        fu ? "Follow-ups drafted" : null,
      ]
        .filter(Boolean)
        .join(" · ");
    }
    case "role":
      return job.description ? "JD loaded" : "No description";
    default:
      return "Open Jobs for full artifacts";
  }
}

const SUMMARY_ROWS: { step: RunnableStage; label: string; doneKey: string }[] = [
  { step: "qualify", label: "Qualify", doneKey: "qualify" },
  { step: "people", label: "People", doneKey: "people" },
  { step: "research", label: "Research", doneKey: "research" },
  { step: "outreach", label: "Outreach", doneKey: "outreach" },
  { step: "apply", label: "Resume / CV", doneKey: "apply" },
  { step: "apply_assist", label: "Apply / Prep", doneKey: "apply_assist" },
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

  return (
    <div className="flex min-h-0 flex-col border-t glass-divider bg-white/15 px-4 py-3 dark:bg-white/5">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div>
          <p className="text-xs font-bold uppercase tracking-wide text-indigo-600">Stage summaries</p>
          <p className="text-[11px] text-slate-500">
            Full contacts, drafts, reports, and PDFs live in Jobs. Run or re-run any stage here.
          </p>
        </div>
        <Link
          href={href}
          className="inline-flex shrink-0 items-center gap-1 rounded-full bg-indigo-600 px-3 py-1.5 text-xs font-bold text-white shadow-sm hover:bg-indigo-500"
        >
          Open in Jobs <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </div>

      <div className="grid gap-1.5 sm:grid-cols-2 lg:grid-cols-3">
        {SUMMARY_ROWS.map(({ step, label, doneKey }) => {
          const done = detail.pipeline?.[doneKey] === "done";
          const active = activeStep === step;
          return (
            <div
              key={step}
              className={cn(
                "flex items-start gap-2 rounded-xl px-2.5 py-2 text-left transition",
                active
                  ? "bg-indigo-50 ring-1 ring-indigo-200 dark:bg-indigo-950/40 dark:ring-indigo-500/30"
                  : "hover:bg-white/40 dark:hover:bg-white/5",
              )}
            >
              <button
                type="button"
                onClick={() => onStepClick?.(step)}
                className="flex min-w-0 flex-1 items-start gap-2 text-left"
              >
                {done ? (
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-500" />
                ) : (
                  <Circle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-300" />
                )}
                <div className="min-w-0 flex-1">
                  <p className="text-[11px] font-bold text-slate-800 dark:text-slate-100">{label}</p>
                  <p className="truncate text-[10px] text-slate-500">{summaryForStep(step, detail)}</p>
                </div>
              </button>
              {step === "apply" ? (
                <ResumeAnalyzeButton
                  jobId={job.id}
                  done={done}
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
                  done={done}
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

      <p className="mt-2 truncate text-[11px] text-slate-500">
        Active:{" "}
        <span className="font-semibold text-slate-700 dark:text-slate-200">
          {summaryForStep(activeStep, detail)}
        </span>
      </p>
    </div>
  );
}
