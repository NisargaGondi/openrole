"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { ExternalLink, FileText, Loader2, Sparkles } from "lucide-react";
import { usePipelineRun } from "@/components/signal/PipelineRunProvider";
import { api } from "@/lib/api";
import {
  pickDefaultResumeLabel,
  sortedResumeAnalyses,
  type ResumeAnalysisEntry,
} from "@/lib/resumeAnalyses";
import { waitForPathARewrite } from "@/lib/pathARewrite";
import type { ApplyResumePack, Job } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useVisibleInterval } from "@/lib/useVisibleInterval";

function scoreTone(score: number | null | undefined) {
  if (score == null) return "bg-slate-100 text-slate-600";
  if (score >= 80) return "bg-emerald-100 text-emerald-800";
  if (score >= 65) return "bg-amber-100 text-amber-900";
  return "bg-rose-100 text-rose-800";
}

function ScorePill({ label, score }: { label: string; score?: number | null }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-bold",
        scoreTone(score),
      )}
    >
      <span className="opacity-70">{label}</span>
      <span>{score ?? "—"}</span>
    </span>
  );
}

type Props = {
  job: Job;
  onRefresh: () => void;
  onLog: (msg: string) => void;
};

export function ResumeComparePanel({ job, onRefresh, onLog }: Props) {
  const { isRunning, runForJob, startRun, finishRun } = usePipelineRun();
  const rewriteRunning = isRunning(job.id) && runForJob(job.id)?.step === "rewrite";
  const [busy, setBusy] = useState(false);
  const [selectedLabel, setSelectedLabel] = useState<string | null>(null);

  const pack: ApplyResumePack | null = job.apply_resume ?? null;
  const analyses = useMemo(() => sortedResumeAnalyses(job), [job]);
  const defaultLabel = useMemo(() => pickDefaultResumeLabel(job), [job]);

  useEffect(() => {
    setSelectedLabel(null);
  }, [job.id]);

  const activeLabel = selectedLabel ?? defaultLabel;
  const selectedEntry: ResumeAnalysisEntry | null =
    analyses.find((entry) => entry.label === activeLabel) ?? analyses[0] ?? null;

  const liveScore = selectedEntry?.score ?? null;
  const liveLabel = selectedEntry?.label ?? defaultLabel;
  const userPickedVariant = Boolean(selectedLabel);

  useEffect(() => {
    let cancelled = false;
    void api.pathARewriteStatus(job.id).then((st) => {
      if (cancelled || st.status !== "running") return;
      onLog("Path A rewrite still running on server…");
      startRun({
        jobId: job.id,
        step: "rewrite",
        company: job.company ?? undefined,
        role: job.title ?? undefined,
        phase: "Path A rewrite",
      });
    });
    return () => {
      cancelled = true;
    };
  }, [job.id, job.company, job.title, onLog, startRun]);

  const pollRewriteCompletion = useCallback(async () => {
    if (busy) return;
    const st = await api.pathARewriteStatus(job.id);
    if (st.status === "running") {
      startRun({
        jobId: job.id,
        step: "rewrite",
        company: job.company ?? undefined,
        role: job.title ?? undefined,
        phase: "Path A rewrite",
      });
      return;
    }
    if (st.status !== "done") return;
    const pack = st.result?.apply_resume;
    const strong = pack?.strongest?.match_score;
    const updated = pack?.updated?.match_score;
    if (pack?.generated_at && pack.generated_at === job.apply_resume?.generated_at) return;
    onLog(`Rewrite ready: ${strong ?? "?"} → ${updated ?? "?"}`);
    onRefresh();
    finishRun(job.id);
  }, [busy, finishRun, job, onLog, onRefresh, startRun]);

  useVisibleInterval(
    () => {
      void pollRewriteCompletion();
    },
    3000,
    rewriteRunning || job.apply_resume?.cursor_rewrite?.status === "running",
  );

  const run = async (reanalyze = false) => {
    setBusy(true);
    startRun({
      jobId: job.id,
      step: "rewrite",
      company: job.company ?? undefined,
      role: job.title ?? undefined,
      phase: "Path A rewrite",
    });
    onLog(
      `Path A rewrite queued for ${liveLabel ?? "strongest"} — runs on server; safe to switch tabs.`,
    );
    try {
      await api.prepareApplyResume(job.id, {
        resume_label: liveLabel ?? undefined,
        prefer_resume_label: userPickedVariant,
        reanalyze,
      });
      const outcome = await waitForPathARewrite(job.id, () => api.pathARewriteStatus(job.id));
      if (outcome.status === "done") {
        const baseScore = selectedEntry?.score ?? outcome.strong ?? "?";
        onLog(`Rewrite ready: ${baseScore} → ${outcome.updated ?? "?"}`);
        onRefresh();
      } else if (outcome.status === "timeout") {
        onLog("Still rewriting on server — check Live Activity or refresh this job in a few minutes.");
      } else {
        onLog(outcome.error);
      }
    } catch (e) {
      onLog(String(e));
    } finally {
      finishRun(job.id);
      setBusy(false);
    }
  };

  const spinning = busy || rewriteRunning;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-slate-800 dark:text-white">
            Strongest vs apply-ready resume
          </h3>
          <p className="mt-1 max-w-2xl text-xs text-muted">
            Uses your evidence against this JD. Runs on the server — safe to switch tabs. Draft only.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => run(false)}
            disabled={spinning || !analyses.length}
            title={!analyses.length ? "Analyze resume fit first" : undefined}
            className="btn-primary inline-flex items-center gap-2 text-sm disabled:opacity-60"
          >
            {spinning ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
            {!analyses.length ? "Analyze first" : "Rewrite for this job"}
          </button>
        </div>
      </div>

      {analyses.length > 1 ? (
        <div className="flex flex-wrap gap-2">
          {analyses.map((entry) => {
            const active = entry.label === activeLabel;
            return (
              <button
                key={entry.label}
                type="button"
                onClick={() => setSelectedLabel(entry.label)}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold transition",
                  active
                    ? "border-indigo-300 bg-indigo-50 text-indigo-800 dark:border-indigo-500/50 dark:bg-indigo-500/20 dark:text-indigo-100"
                    : "border-slate-200 bg-white text-slate-600 hover:border-indigo-200 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300",
                )}
              >
                <span className="max-w-[10rem] truncate">{entry.label}</span>
                <span className={cn("rounded-full px-1.5 py-0.5 text-[10px] font-bold", scoreTone(entry.score))}>
                  {entry.score}
                </span>
              </button>
            );
          })}
        </div>
      ) : null}

      {!pack ? (
        <div className="rounded-2xl border border-dashed border-indigo-200 bg-indigo-50/40 p-4 text-sm text-slate-600 dark:border-indigo-500/30 dark:bg-indigo-500/10">
          Run analysis if scores are empty, then rewrite for this job.
          {selectedEntry ? (
            <p className="mt-2 text-xs">
              Current strongest: <strong>{selectedEntry.label}</strong> ({selectedEntry.score})
            </p>
          ) : null}
        </div>
      ) : (
        <>
          <div className="flex flex-wrap gap-2">
            <ScorePill label="Base" score={liveScore} />
            <ScorePill label="Path A" score={pack.updated?.match_score} />
            {pack.file_stem ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-1 text-[11px] font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                <FileText className="h-3 w-3" />
                {pack.file_stem}.pdf
              </span>
            ) : null}
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <CompareColumn
              title="Selected base resume"
              subtitle={liveLabel ?? "Base resume"}
              score={liveScore}
              preview={selectedEntry?.report.summary ?? pack.strongest?.text_preview}
              pdfHref={
                liveLabel
                  ? `/api/scout/resumes/${encodeURIComponent(liveLabel)}/file`
                  : null
              }
            />
            <CompareColumn
              title="Updated apply resume"
              subtitle="Profile-revamp / onpage-ml"
              score={pack.updated?.match_score}
              preview={pack.updated?.text_preview}
              htmlHref={
                pack.updated?.html_path
                  ? `/api/career-ops/documents/${job.id}/html?v=${encodeURIComponent(pack.generated_at || pack.updated.match_score || "1")}`
                  : null
              }
              pdfHref={
                pack.updated?.pdf_path
                  ? `/api/career-ops/documents/${job.id}/pdf?v=${encodeURIComponent(pack.generated_at || pack.updated.match_score || "1")}`
                  : null
              }
              preferHtml
              keywords={pack.updated?.keywords_applied}
            />
          </div>

          <DeltaPanel pack={pack} />

          {pack.evidence_sources?.length || pack.warnings?.length ? (
            <EvidenceSourcesPanel
              sources={pack.evidence_sources}
              warnings={pack.warnings}
              rounds={pack.evaluation_rounds}
            />
          ) : null}
        </>
      )}
    </div>
  );
}

function CompareColumn({
  title,
  subtitle,
  score,
  source,
  preview,
  htmlHref,
  pdfHref,
  preferHtml,
  keywords,
}: {
  title: string;
  subtitle: string;
  score?: number | null;
  source?: string | null;
  preview?: string | null;
  htmlHref?: string | null;
  pdfHref?: string | null;
  preferHtml?: boolean;
  keywords?: string[];
}) {
  const viewerSrc = preferHtml ? htmlHref || pdfHref || null : pdfHref || htmlHref || null;
  const isPdf = Boolean(
    viewerSrc &&
      (viewerSrc.includes("/file") || viewerSrc.includes("/pdf") || viewerSrc.endsWith(".pdf")),
  );
  const isHtml = Boolean(
    viewerSrc && !isPdf && (htmlHref === viewerSrc || viewerSrc.includes("/html")),
  );

  return (
    <div className="glass-nested flex min-h-[34rem] flex-col rounded-2xl p-4">
      <div className="mb-3 flex items-start justify-between gap-2">
        <div>
          <p className="text-sm font-semibold text-heading">{title}</p>
          <p className="text-xs text-muted">{subtitle}</p>
          {source ? <p className="mt-1 text-[10px] uppercase tracking-wide text-muted">{source}</p> : null}
        </div>
        <ScorePill label="Score" score={score} />
      </div>

      <div className="mb-3 flex flex-wrap gap-2">
        {pdfHref ? (
          <a
            href={pdfHref}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 rounded-full border border-indigo-200 px-3 py-1.5 text-xs font-semibold text-indigo-700"
          >
            Download PDF <ExternalLink className="h-3 w-3" />
          </a>
        ) : null}
        {htmlHref ? (
          <a
            href={htmlHref}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 rounded-full border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-600"
          >
            View HTML <ExternalLink className="h-3 w-3" />
          </a>
        ) : null}
      </div>

      {keywords?.length ? (
        <div className="mb-3 flex flex-wrap gap-1">
          {keywords.slice(0, 10).map((kw) => (
            <span
              key={kw}
              className="rounded-full bg-indigo-50 px-2 py-0.5 text-[10px] font-medium text-indigo-700 dark:bg-indigo-500/20 dark:text-indigo-200"
            >
              {kw}
            </span>
          ))}
        </div>
      ) : null}

      {viewerSrc ? (
        <div className="relative min-h-[28rem] flex-1 overflow-hidden rounded-xl bg-white ring-1 ring-slate-200 dark:ring-slate-700">
          {isPdf ? (
            <object
              data={`${viewerSrc}#view=FitH`}
              type="application/pdf"
              className="absolute inset-0 h-full w-full"
              aria-label={`${title} PDF preview`}
            >
              <p className="p-4 text-xs text-slate-600">
                PDF preview blocked by the browser.{" "}
                <a className="font-semibold text-indigo-700 underline" href={viewerSrc} target="_blank" rel="noreferrer">
                  Open PDF
                </a>
              </p>
            </object>
          ) : (
            <iframe
              title={`${title} preview`}
              src={viewerSrc}
              className="absolute inset-0 h-full w-full border-0 bg-white"
              sandbox={isHtml ? "allow-same-origin" : undefined}
            />
          )}
        </div>
      ) : (
        <pre className="mt-auto max-h-72 flex-1 overflow-auto whitespace-pre-wrap rounded-xl bg-white/70 p-3 font-sans text-[11px] leading-relaxed text-slate-700 ring-1 ring-slate-100 dark:bg-slate-950/40 dark:text-slate-300 dark:ring-slate-800">
          {preview?.trim() || "No preview available yet."}
        </pre>
      )}
    </div>
  );
}

function EvidenceSourcesPanel({
  sources,
  warnings,
  rounds,
}: {
  sources?: string[];
  warnings?: string[];
  rounds?: Array<{
    round?: number;
    coach_score?: number;
    critic_score?: number;
    yoe_penalty_detected?: boolean;
  }>;
}) {
  return (
    <div className="rounded-2xl bg-white/60 p-3 ring-1 ring-slate-200 dark:bg-slate-900/40 dark:ring-slate-700">
      <p className="text-[11px] font-bold uppercase tracking-wide text-muted">Evidence & evaluation</p>
      {sources?.length ? (
        <p className="mt-2 text-xs text-body">
          Loaded {sources.length} sources:{" "}
          <span className="text-muted">{sources.slice(0, 6).join(" · ")}</span>
          {sources.length > 6 ? ` · +${sources.length - 6} more` : ""}
        </p>
      ) : null}
      {rounds?.length ? (
        <p className="mt-2 text-xs text-body">
          Multi-agent rounds:{" "}
          {rounds.map((r) => (
            <span key={r.round} className="mr-2 inline-block rounded bg-slate-100 px-1.5 py-0.5 dark:bg-slate-800">
              R{r.round}: coach {r.coach_score}
              {r.critic_score != null ? ` / critic ${r.critic_score}` : ""}
              {r.yoe_penalty_detected ? " (YOE bias corrected)" : ""}
            </span>
          ))}
        </p>
      ) : null}
      {warnings?.length ? (
        <ul className="mt-2 list-disc space-y-1 pl-4 text-[11px] text-amber-800 dark:text-amber-200">
          {warnings.slice(0, 5).map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function DeltaPanel({ pack }: { pack: ApplyResumePack }) {
  const delta = pack.delta;
  if (!delta) return null;
  const reform = delta.reformulations ?? [];
  const cannot = delta.cannot_add ?? [];
  const covered = delta.already_covered ?? [];

  return (
    <div className="grid gap-3 md:grid-cols-3">
      <div className="rounded-2xl bg-white/60 p-3 ring-1 ring-indigo-100 dark:bg-slate-900/40 dark:ring-indigo-500/20">
        <p className="text-[11px] font-bold uppercase tracking-wide text-muted">Applied reformulations</p>
        {reform.length ? (
          <ul className="mt-2 space-y-2 text-xs text-body">
            {reform.slice(0, 8).map((item, idx) => (
              <li key={`${item.find}-${idx}`}>
                <span className="font-semibold text-indigo-700 dark:text-indigo-300">
                  {item.keyword || "keyword"}
                </span>
                <div className="text-[11px] text-muted">
                  “{item.find.slice(0, 80)}
                  {item.find.length > 80 ? "…" : ""}” → “{item.replace.slice(0, 80)}
                  {item.replace.length > 80 ? "…" : ""}”
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-2 text-xs text-muted">No safe keyword swaps needed.</p>
        )}
      </div>
      <div className="rounded-2xl bg-white/60 p-3 ring-1 ring-amber-100 dark:bg-slate-900/40 dark:ring-amber-500/20">
        <p className="text-[11px] font-bold uppercase tracking-wide text-muted">Cannot add (no evidence)</p>
        {cannot.length ? (
          <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-body">
            {cannot.slice(0, 10).map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        ) : (
          <p className="mt-2 text-xs text-muted">No blocked keywords.</p>
        )}
      </div>
      <div className="rounded-2xl bg-white/60 p-3 ring-1 ring-emerald-100 dark:bg-slate-900/40 dark:ring-emerald-500/20">
        <p className="text-[11px] font-bold uppercase tracking-wide text-muted">Already covered</p>
        {covered.length ? (
          <div className="mt-2 flex flex-wrap gap-1">
            {covered.slice(0, 16).map((item) => (
              <span
                key={item}
                className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-800 dark:bg-emerald-500/20 dark:text-emerald-200"
              >
                {item}
              </span>
            ))}
          </div>
        ) : (
          <p className="mt-2 text-xs text-muted">—</p>
        )}
      </div>
    </div>
  );
}
