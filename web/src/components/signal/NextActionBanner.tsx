"use client";

import Link from "next/link";
import type { PipelineState } from "@/lib/types";
import { deriveNextAction } from "@/lib/nextAction";
import { cn } from "@/lib/utils";

type Props = {
  pipeline?: PipelineState | null;
  jobId?: string;
  /** Optional: also sync Signal rail when user clicks Next. */
  onStepClick?: (step: string) => void;
  className?: string;
};

/**
 * One primary next action. Always deep-links to Jobs when possible —
 * that’s where artifacts live (Signal is mission control).
 */
export function NextActionBanner({ pipeline, jobId, onStepClick, className }: Props) {
  const action = deriveNextAction(pipeline, { jobId });
  const href = action.href ?? "/jobs";

  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-3 rounded-2xl border border-sky-200/80 bg-sky-50/80 px-3 py-2.5 dark:border-sky-800/50 dark:bg-sky-950/40",
        className,
      )}
    >
      <div className="min-w-0 flex-1">
        <p className="text-[10px] font-semibold uppercase tracking-wide text-sky-700 dark:text-sky-300">
          Next
        </p>
        <p className="text-sm font-semibold text-heading">{action.title}</p>
        <p className="text-xs text-muted">{action.detail}</p>
      </div>
      <Link
        href={href}
        onClick={() => {
          if (action.step !== "done") onStepClick?.(action.step);
        }}
        className="btn-primary inline-flex shrink-0 items-center gap-1.5 text-sm"
      >
        {action.cta}
      </Link>
    </div>
  );
}
