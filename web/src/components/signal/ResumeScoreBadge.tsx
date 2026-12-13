"use client";

import { Check, ChevronDown, FileText, TriangleAlert } from "lucide-react";
import type { Job } from "@/lib/types";
import { sortedResumeAnalyses } from "@/lib/resumeAnalyses";
import { Badge } from "@/components/signal/ui";
import { cn } from "@/lib/utils";

/** Resume match (0–100): 80+ strong, 65+ fair, otherwise neutral. */
export function resumeScoreTone(score: number | null | undefined): "success" | "warn" | "neutral" {
  if (score == null) return "neutral";
  if (score >= 80) return "success";
  if (score >= 65) return "warn";
  return "neutral";
}

function stripExtension(label: string): string {
  return label.replace(/\.(pdf|docx?|txt|md|html?)$/i, "");
}

/**
 * Short, scannable names for a set of resume files:
 * "NisargaGondi_Resume_ML.pdf" + "NisargaGondi_Resume_SDE.pdf" → "ML", "SDE".
 */
export function shortResumeNames(labels: string[]): Map<string, string> {
  const bases = labels.map(stripExtension);
  const names = new Map<string, string>();
  if (bases.length < 2) {
    labels.forEach((label, i) => names.set(label, bases[i].replace(/_+/g, " ").trim() || label));
    return names;
  }
  let prefix = bases[0];
  for (const base of bases) {
    while (prefix && !base.startsWith(prefix)) prefix = prefix.slice(0, -1);
  }
  const cut = Math.max(prefix.lastIndexOf("_"), prefix.lastIndexOf("-"), prefix.lastIndexOf(" ")) + 1;
  labels.forEach((label, i) => {
    const short = bases[i].slice(cut).replace(/_+/g, " ").trim();
    names.set(label, short || bases[i].replace(/_+/g, " ").trim() || label);
  });
  return names;
}

function sortedAnalyses(job: Job) {
  return sortedResumeAnalyses(job).map(({ label, report }) => ({ label, report }));
}

type Props = {
  job: Job;
  compact?: boolean;
  className?: string;
};

export function ResumeScoreBadge({ job, compact = false, className }: Props) {
  const analyses = sortedAnalyses(job);
  const scout = job.scout_score;
  const names = shortResumeNames(analyses.map((a) => a.label));

  if (!analyses.length && scout == null) {
    return <Badge className={className}>No resume score</Badge>;
  }

  if (compact && analyses.length === 1) {
    const { label, report } = analyses[0];
    const score = report.match_score ?? job.resume_score;
    if (score == null) return null;
    return (
      <Badge
        tone={resumeScoreTone(score)}
        className={cn("tabular-nums", className)}
        title={typeof report.summary === "string" ? report.summary : label}
      >
        <span className="max-w-[8rem] truncate font-medium opacity-80">{names.get(label) ?? label}</span>
        <span>{score}</span>
      </Badge>
    );
  }

  return (
    <div className={cn("flex flex-wrap items-center gap-1.5", className)}>
      {scout != null && (
        <Badge tone="info" className="tabular-nums" title="Scout relevance, out of 100">
          Scout {scout}/100
        </Badge>
      )}
      {analyses.map(({ label, report }) => {
        const score = report.match_score;
        if (score == null) return null;
        return (
          <Badge
            key={label}
            tone={resumeScoreTone(score)}
            className="tabular-nums"
            title={`${label}: resume match ${score}/100${typeof report.summary === "string" ? `\n\n${report.summary}` : ""}`}
          >
            <span className="max-w-[8rem] truncate font-medium opacity-80">{names.get(label) ?? label}</span>
            <span>{score}/100</span>
          </Badge>
        );
      })}
    </div>
  );
}

function PointList({
  title,
  items,
  tone,
}: {
  title: string;
  items: string[];
  tone: "success" | "warn";
}) {
  const Icon = tone === "success" ? Check : TriangleAlert;
  return (
    <div>
      <p className="text-xs font-semibold text-heading">{title}</p>
      <ul className="mt-1.5 space-y-1">
        {items.map((item, i) => (
          <li key={`${i}-${item}`} className="flex gap-2 text-sm leading-relaxed text-body">
            <Icon
              aria-hidden
              className={cn(
                "mt-[3px] h-3.5 w-3.5 shrink-0",
                tone === "success" ? "text-emerald-600 dark:text-emerald-400" : "text-amber-500 dark:text-amber-400",
              )}
            />
            <span className="min-w-0">{item}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ResumeAnalysisList({ job }: { job: Job }) {
  const analyses = sortedAnalyses(job);
  if (!analyses.length) {
    return <p className="text-sm text-muted">No resume analysis yet.</p>;
  }

  return (
    <div className="divide-y divide-slate-200/70 overflow-hidden rounded-xl border border-slate-200/70 dark:divide-white/10 dark:border-white/10">
      {analyses.map(({ label, report }) => {
        const strengths = (report.strengths ?? []).filter(Boolean).slice(0, 6);
        const gaps = (report.gaps ?? []).filter(Boolean).slice(0, 6);
        return (
          <details key={label} className="group">
            <summary
              className={cn(
                "flex min-h-10 cursor-pointer list-none items-center gap-2 px-3 py-2 outline-none transition-colors",
                "hover:bg-slate-500/[0.04] focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-sky-500/40",
                "[&::-webkit-details-marker]:hidden",
              )}
            >
              <FileText aria-hidden className="h-3.5 w-3.5 shrink-0 text-slate-400" />
              <span className="min-w-0 flex-1 truncate text-sm font-medium text-heading" title={label}>
                {label}
              </span>
              {report.match_score != null ? (
                <Badge tone={resumeScoreTone(report.match_score)} className="tabular-nums">
                  {report.match_score}/100
                </Badge>
              ) : null}
              <ChevronDown aria-hidden className="h-3.5 w-3.5 shrink-0 text-slate-400 transition group-open:rotate-180" />
            </summary>
            <div className="space-y-3 px-3 pb-3 pt-1">
              {report.summary ? (
                <p className="max-w-[75ch] text-sm leading-relaxed text-body">{report.summary}</p>
              ) : null}
              {strengths.length ? <PointList title="Strengths" items={strengths} tone="success" /> : null}
              {gaps.length ? <PointList title="Gaps" items={gaps} tone="warn" /> : null}
            </div>
          </details>
        );
      })}
    </div>
  );
}
