"use client";

import Link from "next/link";
import {
  ArrowRight,
  CheckCircle2,
  ClipboardCheck,
  ClipboardList,
  FileText,
  MessageSquare,
  Search,
  Users,
  type LucideIcon,
} from "lucide-react";
import type { PipelineState } from "@/lib/types";
import { deriveNextAction } from "@/lib/nextAction";
import { cn } from "@/lib/utils";

type Props = {
  pipeline?: PipelineState | null;
  jobId?: string;
  /** Optional: also sync Signal rail when user clicks Next. */
  onStepClick?: (step: string) => void;
  /** Jobs view already on screen; the button is hidden when it would open the same view. */
  activeView?: string;
  className?: string;
};

const STEP_ICONS: Record<string, LucideIcon> = {
  qualify: ClipboardCheck,
  people: Users,
  research: Search,
  outreach: MessageSquare,
  apply: FileText,
  apply_assist: ClipboardList,
  done: CheckCircle2,
};

/** Jobs view each step opens (mirrors lib/nextAction). */
const STEP_VIEW: Record<string, string> = {
  qualify: "qualify",
  people: "people",
  research: "people",
  outreach: "people",
  apply: "resume",
  apply_assist: "application",
};

/** Link styled like <Button variant="subtle" size="md"> (Button renders a <button>). The page's one primary action lives elsewhere. */
const ACTION_LINK =
  "inline-flex h-8 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg bg-sky-500/10 px-3 text-xs font-semibold text-sky-700 outline-none transition hover:bg-sky-500/15 focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-sky-300 dark:hover:bg-sky-500/20";

/**
 * One next action. Always deep-links to Jobs when possible —
 * that's where the work for each step lives (Signal is mission control).
 */
export function NextActionBanner({ pipeline, jobId, onStepClick, activeView, className }: Props) {
  const action = deriveNextAction(pipeline, { jobId });
  const href = action.href ?? "/jobs";
  const done = action.step === "done";
  const Icon = STEP_ICONS[action.step] ?? ArrowRight;
  const alreadyHere = activeView != null && STEP_VIEW[action.step] === activeView;

  return (
    <div className={cn("glass flex items-center gap-3 rounded-2xl px-3 py-2.5", className)}>
      <span
        aria-hidden
        className={cn(
          "flex h-8 w-8 shrink-0 items-center justify-center rounded-xl",
          done
            ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
            : "bg-sky-500/10 text-sky-700 dark:text-sky-300",
        )}
      >
        <Icon className="h-4 w-4" />
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-[11px] font-medium text-muted">{done ? "All steps done" : "Next step"}</p>
        <p className="text-sm font-semibold text-heading" title={action.title}>
          {action.title}
        </p>
        <p className="text-xs leading-relaxed text-muted" title={action.detail}>
          {action.detail}
        </p>
      </div>
      {alreadyHere || (done && activeView != null) ? null : (
        <Link
          href={href}
          onClick={() => {
            if (!done) onStepClick?.(action.step);
          }}
          className={ACTION_LINK}
        >
          {action.cta}
          <ArrowRight className="h-3.5 w-3.5" aria-hidden />
        </Link>
      )}
    </div>
  );
}
