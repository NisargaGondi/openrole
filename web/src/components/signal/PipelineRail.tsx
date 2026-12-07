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
  { key: "role", label: "Role", description: "Posting and target.", icon: Briefcase },
  { key: "qualify", label: "Qualify", description: "Fit and liveness.", icon: Target },
  { key: "people", label: "People", description: "Contacts.", icon: Users },
  { key: "research", label: "Research", description: "Briefs and hooks.", icon: Search },
  { key: "outreach", label: "Outreach", description: "Drafts.", icon: Mail },
  { key: "apply", label: "Resume", description: "Tailored CV.", icon: FileText },
  { key: "apply_assist", label: "Apply", description: "Form assist.", icon: ClipboardCheck },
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
    <div
      className={cn(
        "glass flex h-full flex-col rounded-2xl p-3",
        fillHeight && "min-h-0",
      )}
    >
      <div className="mb-2 flex shrink-0 items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-heading">Pipeline</h3>
        <span className="text-[11px] font-medium text-muted">
          {doneCount}/{STEPS.length}
        </span>
      </div>
      <ol className={cn("space-y-0.5", fillHeight && "min-h-0 flex-1 overflow-y-auto pr-0.5")}>
        {STEPS.map((step, i) => {
          const state = pipeline[step.key] ?? "pending";
          const isSelected = activeStep === step.key;
          const Icon = step.icon;
          return (
            <li key={step.key}>
              <button
                type="button"
                title={step.description}
                onClick={() => onStepClick?.(step.key)}
                className={cn(
                  "flex w-full items-center gap-2 rounded-xl px-2 py-2 text-left transition",
                  isSelected && "bg-sky-50 ring-1 ring-sky-200 dark:bg-sky-950/40 dark:ring-sky-800",
                  state === "done" && !isSelected && "opacity-80",
                )}
              >
                <span
                  className={cn(
                    "flex h-8 w-8 shrink-0 items-center justify-center rounded-full border-2",
                    state === "done" && "border-sky-500 bg-sky-50 text-sky-700 dark:bg-sky-950/50",
                    isSelected &&
                      state !== "done" &&
                      "border-emerald-500 bg-emerald-50 text-emerald-700",
                    !isSelected && state !== "done" && "border-slate-200 text-slate-400",
                  )}
                >
                  {state === "done" ? <Check className="h-3.5 w-3.5" /> : <Icon className="h-3.5 w-3.5" />}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-xs font-semibold text-heading">{step.label}</span>
                  {isSelected ? (
                    <span className="mt-0.5 block text-[10px] leading-snug text-muted">
                      {step.description}
                    </span>
                  ) : null}
                </span>
              </button>
              {i < STEPS.length - 1 ? (
                <div
                  className={cn(
                    "ml-6 h-2 w-px",
                    state === "done" ? "bg-sky-300 dark:bg-sky-700" : "bg-slate-200 dark:bg-slate-700",
                  )}
                />
              ) : null}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
