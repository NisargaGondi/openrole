const API = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

export type PipelineEvent =
  | { type: "start"; message: string }
  | { type: "meta"; thread_id: string }
  | { type: "log"; message: string; node: string }
  | { type: "cancelling"; message: string }
  | { type: "done"; message: string; contact_count?: number; drafts?: number; interrupted?: boolean; errors?: string[] }
  | { type: "cancelled"; message: string }
  | { type: "error"; message: string };

export type PipelineStreamOpts = {
  run_people?: boolean;
  run_research?: boolean;
  run_outreach?: boolean;
  run_resume?: boolean;
  resume_label?: string;
  resume_labels?: string[];
  auto_approve?: boolean;
  /** Check the posting is live and score it first. */
  run_qualify?: boolean;
  /** Read the application form and draft answers (never submits). */
  run_application_prep?: boolean;
  /** Continue past dealbreakers; the choice is saved on the role. */
  override_hard_stops?: boolean;
  /** Research and draft this one person, ignoring the per-role cap. */
  contact_id?: string;
};

export type PipelineProgress = {
  qualify?: string;
  people?: string;
  research?: string;
  outreach?: string;
  apply?: string;
  apply_assist?: string;
};

const STEP_LABELS: Record<string, string> = {
  qualify: "Qualify",
  people: "Find people",
  research: "Research",
  outreach: "Outreach",
  apply: "Resume",
  apply_assist: "Apply",
};

/** Skip stages already marked done — mirrors Streamlit checkbox behavior.

Returns null only when qualify + people/research/outreach/(resume) + apply_assist
are all done. When SSE stages are done but Apply is still pending, returns empty
SSE opts so the header never claims "Pipeline complete".
*/
export function remainingPipelineOpts(
  pipeline: PipelineProgress,
  includeResume = true,
): PipelineStreamOpts | null {
  const run_people = pipeline.people !== "done";
  const run_research = pipeline.research !== "done";
  const run_outreach = pipeline.outreach !== "done";
  // "review" (fact check flagged the tailored resume) runs the rewrite again.
  const run_resume = includeResume && pipeline.apply !== "done";
  const qualifyDone = pipeline.qualify === "done";
  const ssePending = run_people || run_research || run_outreach || run_resume;
  const applyAssistPending =
    pipeline.apply_assist != null && pipeline.apply_assist !== "done";

  if (qualifyDone && !ssePending && !applyAssistPending) {
    return null;
  }

  return {
    run_qualify: !qualifyDone,
    run_application_prep: applyAssistPending,
    run_people,
    run_research,
    run_outreach,
    run_resume,
    // Omit resume_labels → API uses PIPELINE_RESUME_LABELS (ML / SDE / AISec).
    auto_approve: true,
  };
}

/** Ordered remaining step keys for CTA / logging (no arrow chains). */
export function remainingStepKeys(
  pipeline: PipelineProgress,
  includeResume = true,
): string[] {
  const opts = remainingPipelineOpts(pipeline, includeResume);
  if (!opts) return [];
  const parts: string[] = [];
  if (pipeline.qualify !== "done") parts.push("qualify");
  if (opts.run_people) parts.push("people");
  if (opts.run_research) parts.push("research");
  if (opts.run_outreach) parts.push("outreach");
  if (opts.run_resume) parts.push("apply");
  if (pipeline.apply_assist && pipeline.apply_assist !== "done") {
    parts.push("apply_assist");
  }
  return parts;
}

/** Student-facing primary CTA — one next step, never a → chain. */
const STEP_ACTIONS: Record<string, string> = {
  qualify: "Qualify",
  people: "Find people",
  research: "Research people",
  outreach: "Draft outreach",
  apply: "Tailor resume",
  apply_assist: "Prepare application",
};

/** One clear action: the step's verb when one step is left, otherwise "Run pipeline". */
export function pipelineCtaLabel(pipeline: PipelineProgress, includeResume = true): string {
  const keys = remainingStepKeys(pipeline, includeResume);
  if (!keys.length) return "Pipeline complete";
  if (keys.length === 1) return STEP_ACTIONS[keys[0]] ?? "Run pipeline";
  return "Run pipeline";
}

export function describeRemainingSteps(pipeline: PipelineProgress, includeResume = true): string {
  const keys = remainingStepKeys(pipeline, includeResume);
  if (!keys.length) return "All pipeline steps complete";
  return keys.map((k) => STEP_LABELS[k] ?? k).join(", ");
}

/** True when there is at least one SSE stage left to run. */
export function hasRemainingSseSteps(opts: PipelineStreamOpts | null): boolean {
  if (!opts) return false;
  return Boolean(
    opts.run_people ||
      opts.run_research ||
      opts.run_outreach ||
      opts.run_resume ||
      opts.run_qualify ||
      opts.run_application_prep,
  );
}

export function streamPipeline(
  jobId: string,
  opts: PipelineStreamOpts,
  onEvent: (ev: PipelineEvent) => void,
): () => void {
  const q = new URLSearchParams();
  if (opts.run_people) q.set("run_people", "true");
  if (opts.run_research) q.set("run_research", "true");
  if (opts.run_outreach) q.set("run_outreach", "true");
  if (opts.run_resume) q.set("run_resume", "true");
  if (opts.auto_approve) q.set("auto_approve", "true");
  if (opts.run_qualify) q.set("run_qualify", "true");
  if (opts.run_application_prep) q.set("run_application_prep", "true");
  if (opts.override_hard_stops) q.set("override_hard_stops", "true");
  if (opts.contact_id) q.set("contact_id", opts.contact_id);
  if (opts.resume_labels?.length) {
    q.set("resume_labels", opts.resume_labels.join(","));
  } else if (opts.resume_label) {
    q.set("resume_label", opts.resume_label);
  }

  const url = `${API}/api/jobs/${jobId}/pipeline/stream?${q}`;
  const es = new EventSource(url);
  let intentionalClose = false;

  es.onmessage = (ev) => {
    try {
      onEvent(JSON.parse(ev.data) as PipelineEvent);
    } catch {
      /* ignore */
    }
  };
  es.onerror = () => {
    if (intentionalClose) return;
    // Tab navigation closes EventSource — backend may still be running; don't treat as fatal.
    fetch(`${API}/api/pipeline/status`)
      .then((r) => r.json())
      .then((body: { runs?: { job_id: string }[] }) => {
        const still = body.runs?.some((r) => r.job_id === jobId);
        if (!still) {
          onEvent({ type: "error", message: "Connection lost — check API server" });
        }
      })
      .catch(() => {
        onEvent({ type: "error", message: "Connection lost — check API server" });
      });
    intentionalClose = true;
    es.close();
  };

  return () => {
    intentionalClose = true;
    es.close();
  };
}

export async function retryPipeline(
  jobId: string,
  attemptId: string,
  onEvent: (ev: PipelineEvent) => void,
) {
  const response = await fetch(`${API}/api/jobs/${jobId}/pipeline/retry`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ attempt_id: attemptId }),
  });
  if (!response.ok || !response.body) {
    const error = await response.json().catch(() => null);
    throw new Error(error?.detail || "Could not retry preparation.");
  }

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      pending += value;
      const events = pending.split("\n\n");
      pending = events.pop() ?? "";
      for (const event of events) {
        if (!event.startsWith("data: ")) continue;
        const parsed = JSON.parse(event.slice(6)) as PipelineEvent;
        onEvent(parsed);
        if (["done", "cancelled", "error"].includes(parsed.type)) return;
      }
    }
    throw new Error("Lost the preparation connection. Check this role for its latest status.");
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

export function fullPipelineOpts(includeResume = true) {
  return {
    run_people: true,
    run_research: true,
    run_outreach: true,
    run_resume: includeResume,
    auto_approve: true,
  } satisfies PipelineStreamOpts;
}

export function pipelineOptsForStep(step: string) {
  switch (step) {
    case "people":
      return { run_people: true, run_research: false, run_outreach: false, run_resume: false };
    case "research":
      return { run_people: false, run_research: true, run_outreach: false, run_resume: false };
    case "outreach":
      return { run_people: false, run_research: false, run_outreach: true, run_resume: false };
    case "apply":
      return { run_people: false, run_research: false, run_outreach: false, run_resume: true };
    case "apply_assist":
      // Draft / fill / interview prep are button-driven APIs, not SSE.
      return { run_people: false, run_research: false, run_outreach: false, run_resume: false };
    default:
      // Never imply a multi-stage run from an unknown step label.
      return { run_people: false, run_research: false, run_outreach: false, run_resume: false };
  }
}
