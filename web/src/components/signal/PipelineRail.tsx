"use client";

import {
  Briefcase,
  Check,
  ClipboardCheck,
  FileText,
  Mail,
  Search,
  Target,
  Users,
} from "lucide-react";
import type { PipelineState } from "@/lib/types";
import { cn } from "@/lib/utils";

const STEPS: {
  key: string;
  label: string;
  description: string;
  icon: typeof Briefcase;
}[] = [
  { key: "role", label: "Role", description: "Posting and target", icon: Briefcase },
  { key: "qualify", label: "Qualify", description: "Fit score and posting status", icon: Target },
  { key: "apply", label: "Resume", description: "Tailored resume", icon: FileText },
  { key: "apply_assist", label: "Apply", description: "Submit your application", icon: ClipboardCheck },
  { key: "people", label: "People", description: "Recruiters and contacts", icon: Users },
  { key: "research", label: "Research", description: "Briefs and talking points", icon: Search },
  { key: "outreach", label: "Outreach", description: "Reach out and record it", icon: Mail },
];

type Props = {
  pipeline: PipelineState;
  onStepClick?: (key: string) => void;
  activeStep?: string;
  fillHeight?: boolean;
};

export function PipelineRail({ pipeline, onStepClick, activeStep, fillHeight = false }: Props) {
  const doneCount = STEPS.filter((s) => pipeline[s.key] === "done").length;

  return (
    <nav
      aria-label="Pipeline steps"
      className={cn("glass flex h-full flex-col rounded-2xl p-3", fillHeight && "min-h-0")}
    >
      <div className="mb-3 shrink-0 px-1">
        <div className="flex items-baseline justify-between gap-2">
          <h2 className="text-sm font-semibold text-heading">Role progress</h2>
          <span className="text-[11px] tabular-nums text-muted">
            {doneCount} of {STEPS.length} done
          </span>
        </div>
        <div
          role="progressbar"
          aria-label="Pipeline progress"
          aria-valuemin={0}
          aria-valuemax={STEPS.length}
          aria-valuenow={doneCount}
          className="mt-2 h-1 overflow-hidden rounded-full bg-slate-200/70 dark:bg-white/[0.08]"
        >
          <div
            className="h-full rounded-full bg-emerald-500 transition-[width] duration-500 dark:bg-emerald-400"
            style={{ width: `${(doneCount / STEPS.length) * 100}%` }}
          />
        </div>
      </div>

      <ol className={cn("space-y-0.5", fillHeight && "min-h-0 flex-1 overflow-y-auto")}>
        {STEPS.map((step, i) => {
          const done = (pipeline[step.key] ?? "pending") === "done";
          const selected = activeStep === step.key;
          const Icon = step.icon;
          return (
            <li key={step.key} className="relative">
              {i < STEPS.length - 1 ? (
                <span
                  aria-hidden
                  className={cn(
                    "absolute left-[1.375rem] top-[2.125rem] -bottom-2 w-px",
                    done ? "bg-emerald-500/40" : "bg-slate-200 dark:bg-white/10",
                  )}
                />
              ) : null}
              <button
                type="button"
                aria-current={selected ? "step" : undefined}
                title={step.description}
                onClick={() => onStepClick?.(step.key)}
                className={cn(
                  "relative flex w-full items-center gap-2.5 rounded-xl px-2 py-1.5 text-left outline-none transition-colors",
                  "focus-visible:ring-2 focus-visible:ring-sky-500/40",
                  selected
                    ? "bg-sky-500/10 dark:bg-sky-400/10"
                    : "hover:bg-slate-500/[0.06] dark:hover:bg-white/[0.04]",
                )}
              >
                <span
                  className={cn(
                    "flex h-7 w-7 shrink-0 items-center justify-center rounded-full border",
                    done
                      ? "border-emerald-500/30 bg-emerald-50 text-emerald-700 dark:border-emerald-400/30 dark:bg-emerald-950 dark:text-emerald-300"
                      : selected
                        ? "border-sky-500/50 bg-white text-sky-700 dark:border-sky-400/50 dark:bg-slate-900 dark:text-sky-300"
                        : "border-slate-200 bg-white text-slate-400 dark:border-white/10 dark:bg-slate-900",
                  )}
                >
                  {done ? <Check className="h-3.5 w-3.5" strokeWidth={2.5} /> : <Icon className="h-3.5 w-3.5" />}
                </span>
                <span className="min-w-0 flex-1">
                  <span className={cn("block truncate text-xs", selected ? "font-semibold text-heading" : "font-medium text-body")}>
                    {step.label}
                  </span>
                  {selected ? <span className="block truncate text-[11px] text-muted">{step.description}</span> : null}
                </span>
                <span className="sr-only">{done ? "(done)" : "(not done)"}</span>
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
