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
    detail: "Confirm fit and that the posting is still live.",
    cta: "Open Qualify",
  },
  {
    key: "people",
    title: "Find people",
    detail: "Pull recruiters and hiring managers you can reach.",
    cta: "Open People",
  },
  {
    key: "research",
    title: "Research & personalize",
    detail: "Build hooks before you draft outreach.",
    cta: "Open Research",
  },
  {
    key: "outreach",
    title: "Draft outreach",
    detail: "Write messages you send yourself — nothing auto-sends.",
    cta: "Open Outreach",
  },
  {
    key: "apply",
    title: "Tailor your resume",
    detail: "Generate a role-specific CV before you apply.",
    cta: "Open Resume",
  },
  {
    key: "apply_assist",
    title: "Draft the application",
    detail: "Scrape the form and fill fields. You submit in the browser.",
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
    title: "Pipeline ready",
    detail: "Review drafts in Jobs, then submit the application yourself.",
    cta: "Open Jobs",
    href: opts?.jobId ? `/jobs?job=${encodeURIComponent(opts.jobId)}` : "/jobs",
  };
}
