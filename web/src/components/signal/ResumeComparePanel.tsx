"use client";

import { useCallback, useEffect, useId, useMemo, useState } from "react";
import { ArrowRight, ChevronDown, ExternalLink, FileText, Sparkles, TriangleAlert } from "lucide-react";
import { usePipelineRun } from "@/components/signal/PipelineRunProvider";
import { Select } from "@/components/signal/FilterControls";
import { resumeScoreTone, shortResumeNames } from "@/components/signal/ResumeScoreBadge";
import { Badge, Button, EmptyState } from "@/components/signal/ui";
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

const REWRITE_PHASE = "Resume rewrite";

const LINK_BUTTON = cn(
  "inline-flex h-7 items-center gap-1 rounded-lg border px-2.5 text-[11px] font-semibold outline-none transition",
  "border-slate-200/80 bg-white/60 text-slate-700 hover:border-slate-300 hover:bg-white/90 focus-visible:ring-2 focus-visible:ring-sky-500/40",
  "dark:border-white/10 dark:bg-white/[0.04] dark:text-slate-200 dark:hover:border-white/20 dark:hover:bg-white/[0.08]",
);

function ScoreBadge({ label, score }: { label: string; score?: number | null }) {
  return (
    <Badge tone={resumeScoreTone(score)} className="h-6 px-2.5 text-[11px] tabular-nums">
      <span className="font-medium opacity-75">{label}</span>
      {score ?? "–"}
    </Badge>
  );
}

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max).trimEnd()}…` : text;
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
  const [showKeywords, setShowKeywords] = useState(false);
  const keywordsId = useId();

  const pack: ApplyResumePack | null = job.apply_resume ?? null;
  const keywords = pack?.updated?.keywords_applied ?? [];
  // The deep rewrite records only the keywords it worked in. Its delta copies that list into
  // "already covered" and leaves the other lists empty, so the three-box breakdown would be wrong.
  const showDelta = pack?.method !== "path_a_deep_rewrite";
  const analyses = useMemo(() => sortedResumeAnalyses(job), [job]);
  const defaultLabel = useMemo(() => pickDefaultResumeLabel(job), [job]);
  const names = useMemo(() => shortResumeNames(analyses.map((a) => a.label)), [analyses]);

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
      onLog("Resume rewrite still running on the server…");
      startRun({
        jobId: job.id,
        step: "rewrite",
        company: job.company ?? undefined,
        role: job.title ?? undefined,
        phase: REWRITE_PHASE,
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
        phase: REWRITE_PHASE,
      });
      return;
    }
    if (st.status !== "done") return;
    const pack = st.result?.apply_resume;
    const strong = pack?.strongest?.match_score;
    const updated = pack?.updated?.match_score;
    if (pack?.generated_at && pack.generated_at === job.apply_resume?.generated_at) return;
    onLog(`Rewrite ready: ${strong ?? "?"} to ${updated ?? "?"}`);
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
      phase: REWRITE_PHASE,
    });
    onLog(
      `Rewriting ${liveLabel ?? "your strongest resume"} for this job. It runs on the server, so you can switch tabs.`,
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
        onLog(`Rewrite ready: ${baseScore} to ${outcome.updated ?? "?"}`);
        onRefresh();
      } else if (outcome.status === "timeout") {
        onLog("Still rewriting on the server. Check Live activity or refresh this job in a few minutes.");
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
  const rewriteButton = (variant: "primary" | "secondary", label: string) => (
    <Button
      variant={variant}
      icon={<Sparkles className="h-3.5 w-3.5" />}
      loading={spinning}
      disabled={!analyses.length}
      title={!analyses.length ? "Analyze resume fit first" : undefined}
      onClick={() => void run(false)}
    >
      {spinning ? "Rewriting…" : label}
    </Button>
  );

  const updatedScore = pack?.updated?.match_score;
  const delta = liveScore != null && updatedScore != null ? updatedScore - liveScore : null;
  const docVersion = encodeURIComponent(pack?.generated_at || String(pack?.updated?.match_score ?? "") || "1");

  return (
    <section className="space-y-4" aria-label="Tailored resume">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-heading">Tailored resume</h3>
          <p className="mt-0.5 max-w-2xl text-xs text-muted">
            Rewrites your strongest resume for this job using only your own experience. It runs on the
            server, so you can switch tabs.
          </p>
        </div>
        {pack ? rewriteButton("secondary", "Rewrite again") : null}
      </div>

      {analyses.length > 1 ? (
        <Select
          label="Base resume"
          showLabel
          value={activeLabel ?? ""}
          onChange={(v) => setSelectedLabel(v)}
          menuWidth={280}
          className="max-w-full"
          options={analyses.map((entry) => ({
            value: entry.label,
            label: names.get(entry.label) ?? entry.label,
            hint: entry.label,
            status: String(entry.score),
            statusTone:
              resumeScoreTone(entry.score) === "success"
                ? "ok"
                : resumeScoreTone(entry.score) === "warn"
                  ? "warn"
                  : "muted",
          }))}
        />
      ) : null}

      {!pack ? (
        <div className="rounded-xl border border-dashed border-slate-300/80 dark:border-white/15">
          <EmptyState
            className="py-8"
            icon={<FileText className="h-4 w-4" />}
            title="No tailored resume yet"
            description={
              selectedEntry
                ? `Starts from ${selectedEntry.label}, which scores ${selectedEntry.score} for this job.`
                : "Analyze your resumes first, then rewrite the strongest one for this job."
            }
            action={rewriteButton("primary", "Rewrite for this job")}
          />
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <ScoreBadge label="Original" score={liveScore} />
            <ArrowRight aria-label="to" className="h-3.5 w-3.5 text-slate-400" />
            <ScoreBadge label="Tailored" score={updatedScore} />
            {delta ? (
              <span
                className={cn(
                  "text-xs font-semibold tabular-nums",
                  delta > 0 ? "text-emerald-700 dark:text-emerald-300" : "text-rose-700 dark:text-rose-300",
                )}
              >
                {delta > 0 ? `+${delta}` : delta}
              </span>
            ) : null}
            {keywords.length ? (
              <Button
                variant="ghost"
                size="sm"
                className="ml-auto"
                aria-expanded={showKeywords}
                aria-controls={keywordsId}
                icon={<ChevronDown aria-hidden className={cn("h-3.5 w-3.5 transition", showKeywords && "rotate-180")} />}
                onClick={() => setShowKeywords((v) => !v)}
              >
                {keywords.length === 1 ? "1 keyword worked in" : `${keywords.length} keywords worked in`}
              </Button>
            ) : null}
          </div>

          {keywords.length ? (
            <div
              id={keywordsId}
              hidden={!showKeywords}
              className="rounded-xl border border-slate-200/70 p-3 dark:border-white/10"
            >
              <p className="mb-1.5 text-[11px] text-muted">
                Terms from the job posting that the tailored resume ties to your own experience.
              </p>
              <div className="flex flex-wrap gap-1">
                {keywords.map((kw, i) => (
                  <Badge key={`${kw}-${i}`} tone="info" wrap>
                    {kw}
                  </Badge>
                ))}
              </div>
            </div>
          ) : null}

          {/* On wide screens both columns share one row grid (subgrid), so the two
              previews start at the same height whatever sits above them. */}
          <div className="grid gap-4 xl:grid-cols-2 xl:grid-rows-[auto_auto_1fr] xl:gap-y-2">
            <CompareColumn
              title="Original resume"
              subtitle={liveLabel ?? "Base resume"}
              score={liveScore}
              preview={selectedEntry?.report.summary ?? pack.strongest?.text_preview}
              pdfHref={liveLabel ? `/api/scout/resumes/${encodeURIComponent(liveLabel)}/file` : null}
            />
            <CompareColumn
              title="Tailored resume"
              subtitle={
                pack.updated?.download_name || (pack.file_stem ? `${pack.file_stem}.pdf` : "Rewritten for this job")
              }
              score={updatedScore}
              preview={pack.updated?.text_preview}
              htmlHref={pack.updated?.html_path ? `/api/career-ops/documents/${job.id}/html?v=${docVersion}` : null}
              pdfHref={pack.updated?.pdf_path ? `/api/career-ops/documents/${job.id}/pdf?v=${docVersion}` : null}
            />
          </div>

          {showDelta ? <DeltaPanel pack={pack} /> : null}

          {pack.evidence_sources?.length || pack.warnings?.length || pack.evaluation_rounds?.length ? (
            <EvidenceSourcesPanel
              sources={pack.evidence_sources}
              warnings={pack.warnings}
              rounds={pack.evaluation_rounds}
            />
          ) : null}
        </>
      )}
    </section>
  );
}

/** Drop the "### SOURCE: /path/to/file" header the extractor prepends. */
function cleanPreview(text: string | null | undefined): string {
  return (text ?? "")
    .split("\n")
    .filter((line) => !/^#+\s*SOURCE:/i.test(line.trim()))
    .join("\n")
    .trim();
}

function CompareColumn({
  title,
  subtitle,
  score,
  preview,
  htmlHref,
  pdfHref,
  preferHtml,
}: {
  title: string;
  subtitle: string;
  score?: number | null;
  preview?: string | null;
  htmlHref?: string | null;
  pdfHref?: string | null;
  preferHtml?: boolean;
}) {
  const viewerSrc = preferHtml ? htmlHref || pdfHref || null : pdfHref || htmlHref || null;
  const isPdf = Boolean(
    viewerSrc &&
      (viewerSrc.includes("/file") || viewerSrc.includes("/pdf") || viewerSrc.endsWith(".pdf")),
  );
  const isHtml = Boolean(
    viewerSrc && !isPdf && (htmlHref === viewerSrc || viewerSrc.includes("/html")),
  );

  // Always three children (header, links, preview): on wide screens they sit in the
  // shared subgrid rows, so a missing row would shift this column's preview.
  return (
    <div className="glass-nested flex min-h-[34rem] min-w-0 flex-col gap-2 rounded-2xl p-3 xl:row-span-3 xl:grid xl:grid-cols-1 xl:grid-rows-subgrid">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-sm font-semibold text-heading">{title}</p>
          <p className="truncate text-xs text-muted" title={subtitle}>
            {subtitle}
          </p>
        </div>
        <ScoreBadge label="Score" score={score} />
      </div>

      <div className="flex flex-wrap gap-1.5">
        {pdfHref ? (
          <a href={pdfHref} target="_blank" rel="noreferrer" className={LINK_BUTTON}>
            Open PDF <ExternalLink aria-hidden className="h-3 w-3 opacity-60" />
          </a>
        ) : null}
        {htmlHref ? (
          <a href={htmlHref} target="_blank" rel="noreferrer" className={LINK_BUTTON}>
            Open web version <ExternalLink aria-hidden className="h-3 w-3 opacity-60" />
          </a>
        ) : null}
      </div>

      {viewerSrc ? (
        <div className="relative min-h-[28rem] flex-1 overflow-hidden rounded-xl bg-white ring-1 ring-slate-200 dark:ring-white/10">
          {isPdf ? (
            <object
              data={`${viewerSrc}#view=FitH`}
              type="application/pdf"
              className="absolute inset-0 h-full w-full"
              aria-label={`${title} PDF preview`}
            >
              <p className="p-4 text-xs text-slate-600">
                The browser blocked the PDF preview.{" "}
                <a className="font-semibold text-sky-700 underline" href={viewerSrc} target="_blank" rel="noreferrer">
                  Open the PDF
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
        <div className="max-h-[28rem] min-h-0 flex-1 overflow-auto whitespace-pre-wrap rounded-xl bg-slate-500/[0.05] p-3 text-xs leading-relaxed text-body dark:bg-white/[0.03]">
          {cleanPreview(preview) || <span className="text-muted">No preview yet.</span>}
        </div>
      )}
    </div>
  );
}

/** Readable names for evidence sources (no folders or internal prefixes). */
function sourceName(source: string): string {
  if (source === "candidate_profile") return "Candidate profile";
  const [prefix, ...restParts] = source.split(":");
  const rest = restParts.join(":");
  if (prefix === "github_readme" && rest) {
    const repo = rest.replace(/\/+$/, "").split("/").pop();
    return repo ? `GitHub: ${repo}` : "GitHub README";
  }
  if (prefix === "google_doc" && rest) return `Google Doc: ${rest}`;
  if (prefix === "career_ops" && rest) {
    if (/cv\.md$/i.test(rest)) return "CV";
    if (/profile/i.test(rest)) return "Profile";
  }
  const base = source.split(/[\\/]/).pop() || source;
  return base.replace(/^career_ops:/, "");
}

/** Plain wording for known pipeline warnings. */
function warningText(warning: string): string {
  const github = /^GitHub README fetch failed:\s*(\S+)/i.exec(warning);
  if (github) return `Couldn't read the GitHub README for ${github[1].replace(/\/+$/, "").split("/").pop()}.`;
  const doc = /^Google Doc `([^`]+)`:\s*Could not export/i.exec(warning);
  if (doc) return `Couldn't export the Google Doc for ${doc[1]}.`;
  if (/article-digest\.md missing/i.test(warning)) {
    return "No proof-points digest found. Add one for richer rewrites.";
  }
  return warning.replace(/`/g, "");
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
  const [showSources, setShowSources] = useState(false);
  const names = useMemo(() => Array.from(new Set((sources ?? []).map(sourceName))), [sources]);
  const VISIBLE = 30;

  return (
    <section className="space-y-3 rounded-xl border border-slate-200/70 p-3 dark:border-white/10" aria-label="Evidence and review">
      <h4 className="text-xs font-semibold text-heading">Evidence and review</h4>
      {sources?.length ? (
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-xs text-body">
              Based on <span className="tabular-nums">{sources.length}</span> sources from your files and profile.
            </p>
            <Button
              variant="ghost"
              size="sm"
              aria-expanded={showSources}
              icon={<ChevronDown className={cn("h-3.5 w-3.5 transition", showSources && "rotate-180")} />}
              onClick={() => setShowSources((v) => !v)}
            >
              {showSources ? "Hide sources" : "Show sources"}
            </Button>
          </div>
          {showSources ? (
            <div className="mt-1.5 flex flex-wrap gap-1">
              {names.slice(0, VISIBLE).map((name) => (
                <Badge key={name} className="max-w-[16rem]" title={name}>
                  <span className="truncate">{name}</span>
                </Badge>
              ))}
              {names.length > VISIBLE ? (
                <span className="self-center text-[11px] text-muted">and {names.length - VISIBLE} more</span>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
      {rounds?.length ? (
        <div>
          <p className="mb-1 text-[11px] text-muted">Review rounds</p>
          <ul className="flex flex-wrap gap-1.5">
            {rounds.map((r, i) => (
              <li key={r.round ?? i}>
                <Badge className="tabular-nums" wrap>
                  Round {r.round ?? i + 1}: coach {r.coach_score ?? "–"}
                  {r.critic_score != null ? `, critic ${r.critic_score}` : ""}
                  {r.yoe_penalty_detected ? ", experience bias corrected" : ""}
                </Badge>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {warnings?.length ? (
        <ul className="space-y-1">
          {warnings.slice(0, 5).map((w) => (
            <li key={w} className="flex gap-1.5 text-xs text-amber-800 dark:text-amber-300" title={w}>
              <TriangleAlert aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span className="min-w-0">{warningText(w)}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

function DeltaBlock({
  title,
  count,
  empty,
  children,
}: {
  title: string;
  count: number;
  empty: string;
  children: React.ReactNode;
}) {
  return (
    <div className="min-w-0 rounded-xl border border-slate-200/70 p-3 dark:border-white/10">
      <p className="flex items-baseline gap-1.5 text-xs font-semibold text-heading">
        {title}
        <span className="font-normal tabular-nums text-muted">{count}</span>
      </p>
      {count ? <div className="mt-2">{children}</div> : <p className="mt-2 text-xs text-muted">{empty}</p>}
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
      <DeltaBlock title="Rewritten lines" count={reform.length} empty="No keyword swaps were needed.">
        <ul className="space-y-2.5">
          {reform.slice(0, 8).map((item, idx) => (
            <li key={`${item.find}-${idx}`} className="text-xs">
              {item.keyword ? (
                <Badge tone="info" wrap>
                  {item.keyword}
                </Badge>
              ) : null}
              <p className="mt-1 text-muted" title={item.find}>
                <span className="font-medium">Before: </span>
                {truncate(item.find, 80)}
              </p>
              <p className="mt-0.5 text-body" title={item.replace}>
                <span className="font-medium text-heading">After: </span>
                {truncate(item.replace, 80)}
              </p>
            </li>
          ))}
        </ul>
      </DeltaBlock>
      <DeltaBlock title="Not added, no evidence" count={cannot.length} empty="Nothing was left out.">
        <ul className="space-y-1">
          {cannot.slice(0, 10).map((item) => (
            <li key={item} className="flex gap-1.5 text-xs text-body">
              <span aria-hidden className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-slate-400" />
              <span className="min-w-0">{item}</span>
            </li>
          ))}
        </ul>
      </DeltaBlock>
      <DeltaBlock title="Already covered" count={covered.length} empty="None listed.">
        <div className="flex flex-wrap gap-1">
          {covered.slice(0, 16).map((item) => (
            <Badge key={item} tone="success" wrap>
              {item}
            </Badge>
          ))}
        </div>
      </DeltaBlock>
    </div>
  );
}
