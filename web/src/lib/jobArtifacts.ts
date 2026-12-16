import type { Job, JobDetail, PipelineState } from "@/lib/types";

/** Right-pane artifact keys on the Jobs workspace. */
export type JobArtifactKey =
  | "role"
  | "qualify"
  | "people"
  | "resume"
  | "application"
  | "interview"
  | "followups"
  /** @deprecated mapped → people */
  | "outreach"
  /** @deprecated mapped → resume */
  | "documents";

/** Pipeline stages that can be run / re-run from UI controls. */
export type StageRunKey =
  | "qualify"
  | "people"
  | "research"
  | "outreach"
  | "apply"
  | "apply_assist"
  | "documents";

/** Report order follows the user workflow. Pipeline execution is independent. */
export const JOB_ARTIFACTS: {
  key: Exclude<JobArtifactKey, "outreach" | "documents">;
  label: string;
  description: string;
}[] = [
  {
    key: "role",
    label: "Role description",
    description: "Responsibilities and requirements from the posting",
  },
  {
    key: "qualify",
    label: "Qualify report",
    description: "How the role fits your background and which requirements to check",
  },
  {
    key: "resume",
    label: "Resume analysis",
    description: "How your resumes match, the gaps, and a tailored resume",
  },
  {
    key: "application",
    label: "Application draft",
    description: "Review the application questions and your draft answers",
  },
  {
    key: "people",
    label: "People and outreach",
    description: "Contacts at this company, research notes, and draft messages",
  },
  {
    key: "interview",
    label: "Interview prep",
    description: "Practice questions and examples from your experience",
  },
  {
    key: "followups",
    label: "Follow-ups",
    description: "Scheduled follow-ups and messages ready to review",
  },
];

export function applicationProgress(job: Job) {
  if (job.status !== "applied") return null;
  if (job.application_review?.paused) return "hold";
  return job.outreach_sent || (job.sent_email_count ?? 0) > 0 ? "complete" : "reach_out";
}

export function displaySteps(job: Job, pipeline: PipelineState): PipelineState {
  return {
    ...pipeline,
    apply_assist: job.readiness?.stage === "applied" || job.status === "applied" ? "done" : "pending",
    outreach: job.outreach_sent || (job.sent_email_count ?? 0) > 0 ? "done" : "pending",
  };
}

export const DEFAULT_JOB_ARTIFACT: JobArtifactKey = "role";

export function normalizeArtifactKey(v: string | null | undefined): JobArtifactKey {
  if (v === "outreach") return "people";
  if (v === "documents") return "resume";
  if (v && JOB_ARTIFACTS.some((a) => a.key === v)) return v as JobArtifactKey;
  return DEFAULT_JOB_ARTIFACT;
}

export function pipelineForJob(job: Job, detail?: JobDetail | null): PipelineState {
  return detail?.pipeline ?? job.pipeline ?? {};
}

export function artifactAvailable(
  key: JobArtifactKey,
  job: Job,
  detail?: JobDetail | null,
): boolean {
  const pipeline = pipelineForJob(job, detail);
  const resolved = normalizeArtifactKey(key);
  switch (resolved) {
    case "people":
      return (
        (detail?.contacts?.length ?? job.contact_count ?? 0) > 0 ||
        (detail?.drafts?.length ?? job.draft_count ?? 0) > 0 ||
        pipeline.people === "done" ||
        pipeline.outreach === "done"
      );
    case "qualify":
      return Boolean(job.evaluation?.evaluated_at || job.evaluation?.score != null) && !job.evaluation?.error;
    case "resume":
      return Boolean(
        job.resume_score != null ||
          job.resume_report ||
          job.resume_analyses ||
          job.documents?.tailored_pdf_path ||
          job.documents?.html_path,
      );
    case "application":
      return pipeline.apply_assist === "done";
    case "interview":
      return Boolean(job.interview_prep?.generated_at || job.interview_prep?.markdown);
    case "followups":
      return Boolean((job.followups?.items?.length ?? job.followups?.item_count ?? 0) > 0);
    case "role":
      return Boolean(job.description);
    default:
      return false;
  }
}

/** Map artifact dropdown → runnable stage (null = view-only). */
export function artifactRunStep(key: JobArtifactKey): StageRunKey | null {
  switch (normalizeArtifactKey(key)) {
    case "people":
      return "people";
    case "qualify":
      return "qualify";
    case "resume":
      return "apply";
    case "application":
    case "interview":
    case "followups":
      return "apply_assist";
    default:
      return null;
  }
}

export function stageChips(job: Job, detail?: JobDetail | null): {
  key: string;
  label: string;
  done: boolean;
  runStep: StageRunKey;
  artifact: JobArtifactKey;
}[] {
  const pipeline = displaySteps(job, pipelineForJob(job, detail));
  return [
    {
      key: "qualify",
      label: "Qualify",
      done: pipeline.qualify === "done" || artifactAvailable("qualify", job, detail),
      runStep: "qualify",
      artifact: "qualify",
    },
    {
      key: "resume",
      label: "Resume",
      done: pipeline.apply === "done" || artifactAvailable("resume", job, detail),
      runStep: "apply",
      artifact: "resume",
    },
    {
      key: "apply",
      label: "Apply",
      done: pipeline.apply_assist === "done",
      runStep: "apply_assist",
      artifact: "application",
    },
    {
      key: "people",
      label: "People",
      done: pipeline.people === "done" || artifactAvailable("people", job, detail),
      runStep: "people",
      artifact: "people",
    },
    {
      key: "research",
      label: "Research",
      done: pipeline.research === "done",
      runStep: "research",
      artifact: "people",
    },
    {
      key: "outreach",
      label: "Outreach",
      done: pipeline.outreach === "done",
      runStep: "outreach",
      artifact: "people",
    },
  ];
}

export function jobsHref(jobId: string, artifact: JobArtifactKey = DEFAULT_JOB_ARTIFACT): string {
  return `/jobs?job=${encodeURIComponent(jobId)}&view=${encodeURIComponent(normalizeArtifactKey(artifact))}`;
}

/** Cache-bust key for tailored HTML/PDF download links (tracks regen time). */
export function tailoredDocumentCacheKey(
  job: Pick<Job, "documents" | "apply_resume">,
): string {
  return (
    job.documents?.generated_at ||
    job.apply_resume?.generated_at ||
    String(job.apply_resume?.updated?.match_score ?? "") ||
    "1"
  );
}

export function tailoredDocumentHref(
  jobId: string,
  kind: "pdf" | "html",
  cacheKey: string,
): string {
  return `/api/career-ops/documents/${jobId}/${kind}?v=${encodeURIComponent(cacheKey)}`;
}
