import type { Job, ResumeAnalysis } from "@/lib/types";

export type ResumeAnalysisEntry = {
  label: string;
  score: number;
  report: ResumeAnalysis;
};

/** Sorted resume analyses (highest match_score first). */
export function sortedResumeAnalyses(job: Job): ResumeAnalysisEntry[] {
  const map = job.resume_analyses ?? {};
  const entries = Object.entries(map).map(([key, report]) => ({
    label: report.resume_label ?? key,
    score: report.match_score ?? 0,
    report,
  }));
  entries.sort((a, b) => b.score - a.score);
  if (entries.length) return entries;

  if (job.resume_report && job.resume_score != null) {
    const report = job.resume_report as ResumeAnalysis;
    const label =
      job.resume_label ??
      (typeof report.resume_label === "string" ? report.resume_label : "Resume");
    return [{ label, score: job.resume_score, report }];
  }
  return [];
}

export function pickDefaultResumeLabel(job: Job): string | null {
  return sortedResumeAnalyses(job)[0]?.label ?? job.resume_label ?? null;
}
