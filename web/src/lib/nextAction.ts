import type { PipelineState } from "@/lib/types";

export type NextAction = {
  step: string;
  title: string;
  detail: string;
  cta: string;
  /** Where the work actually lives (Jobs artifacts). */
  href?: string;
};

/** Map pipeline step → Jobs artifact view. */
const STEP_TO_VIEW: Record<string, string> = {
  qualify: "qualify",
  people: "people",
  research: "people",
  outreach: "people",
  apply: "resume",
  apply_assist: "application",
};

const ORDER: { key: string; title: string; detail: string; cta: string }[] = [
  {
    key: "qualify",
    title: "Qualify this role",
    detail: "Check the requirements and whether the role is still open.",
    cta: "Open Qualify",
  },
  {
    key: "people",
    title: "Find people",
    detail: "Look for a recruiter or hiring manager at this company.",
    cta: "Open People",
  },
  {
    key: "research",
    title: "Research your contacts",
    detail: "Find talking points before you draft outreach.",
    cta: "Open Research",
  },
  {
    key: "outreach",
    title: "Draft outreach",
    detail: "Review each message before you send it.",
    cta: "Open Outreach",
  },
  {
    key: "apply",
    title: "Tailor your resume",
    detail: "Choose which experience to highlight for this role.",
    cta: "Open Resume",
  },
  {
    key: "apply_assist",
    title: "Draft the application",
    detail: "Draft answers to the application form. You submit it yourself.",
    cta: "Open Apply",
  },
];

function jobsHref(jobId: string, step: string): string {
  const view = STEP_TO_VIEW[step] ?? "role";
  return `/jobs?job=${encodeURIComponent(jobId)}&view=${encodeURIComponent(view)}`;
}

/** Single next step — ADHD-friendly. Work opens in Jobs. */
export function deriveNextAction(
  pipeline: PipelineState | null | undefined,
  opts?: { jobId?: string },
): NextAction {
  const p = pipeline ?? {};
  for (const step of ORDER) {
    if ((p[step.key] ?? "pending") !== "done") {
      return {
        step: step.key,
        title: step.title,
        detail: step.detail,
        cta: step.cta,
        href: opts?.jobId ? jobsHref(opts.jobId, step.key) : undefined,
      };
    }
  }
  return {
    step: "done",
    title: "Ready to apply",
    detail: "Review drafts in Jobs, then submit the application yourself.",
    cta: "Open Jobs",
    href: opts?.jobId ? `/jobs?job=${encodeURIComponent(opts.jobId)}` : "/jobs",
  };
}
