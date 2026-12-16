const KEY = "openrole_pipeline_runs";
const LEGACY_KEY = "openrole_pipeline_run";

export type PipelineRunState = {
  jobId: string;
  step: string;
  company?: string;
  /** Job title — distinguishes multiple roles at the same company. */
  role?: string;
  /** Live sub-step while a full pipeline is running (e.g. Finding people). */
  phase?: string;
  startedAt: string;
  status?: "running" | "cancelling";
};

/** One-line label for chip / list: "Google · Software Engineer". */
export function pipelineRunLabel(run: Pick<PipelineRunState, "company" | "role">): string {
  const company = (run.company || "").trim();
  const role = (run.role || "").trim();
  if (company && role) return `${company} · ${role}`;
  return company || role || "Role";
}

/** Prefer live phase over coarse step (Full pipeline → Finding people). */
export function pipelineStageLabel(run: Pick<PipelineRunState, "step" | "phase" | "status">): string {
  if (run.status === "cancelling") return "Cancelling…";
  const phase = (run.phase || "").trim();
  if (phase) return phase;
  return stepLabel(run.step);
}

function readRaw(): unknown {
  if (typeof window === "undefined") return null;
  try {
    const raw = sessionStorage.getItem(KEY) ?? sessionStorage.getItem(LEGACY_KEY);
    if (!raw) return null;
    return JSON.parse(raw) as unknown;
  } catch {
    return null;
  }
}

function normalizeRuns(raw: unknown): PipelineRunState[] {
  if (!raw) return [];
  if (Array.isArray(raw)) {
    return raw.filter(
      (r): r is PipelineRunState =>
        !!r && typeof r === "object" && typeof (r as PipelineRunState).jobId === "string",
    );
  }
  if (typeof raw === "object" && raw !== null && "jobId" in raw) {
    return [raw as PipelineRunState];
  }
  return [];
}

export function loadPipelineRuns(): PipelineRunState[] {
  return normalizeRuns(readRaw());
}

export function savePipelineRuns(runs: PipelineRunState[]) {
  if (typeof window === "undefined") return;
  if (!runs.length) {
    clearPipelineRuns();
    return;
  }
  sessionStorage.setItem(KEY, JSON.stringify(runs));
  sessionStorage.removeItem(LEGACY_KEY);
}

export function clearPipelineRuns() {
  if (typeof window === "undefined") return;
  sessionStorage.removeItem(KEY);
  sessionStorage.removeItem(LEGACY_KEY);
}

/** @deprecated Prefer loadPipelineRuns — kept for older call sites. */
export function loadPipelineRun(): PipelineRunState | null {
  const runs = loadPipelineRuns();
  return runs.length ? runs[runs.length - 1] : null;
}

/** @deprecated Prefer savePipelineRuns */
export function savePipelineRun(run: PipelineRunState) {
  const rest = loadPipelineRuns().filter((r) => r.jobId !== run.jobId);
  savePipelineRuns([...rest, run]);
}

/** @deprecated Prefer clearPipelineRuns */
export function clearPipelineRun() {
  clearPipelineRuns();
}

export function stepLabel(step: string): string {
  const labels: Record<string, string> = {
    pipeline: "Full pipeline",
    qualify: "Qualifying",
    people: "Finding people",
    research: "Researching contacts",
    outreach: "Drafting outreach",
    apply: "Resume analysis",
    rewrite: "Resume rewrite",
    documents: "Building the resume PDF",
    apply_assist: "Apply & interview prep",
  };
  return labels[step] ?? "Pipeline";
}
