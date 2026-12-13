"use client";

import { useState, type ReactNode } from "react";
import { Check, ChevronDown, FileText, MessagesSquare, RefreshCw, Sparkles, TriangleAlert } from "lucide-react";
import type { InterviewPrepPayload, Job } from "@/lib/types";
import { api } from "@/lib/api";
import { FormattedText, formatDay, humanizeKey } from "@/components/signal/FormattedText";
import { Badge, Button, EmptyState } from "@/components/signal/ui";
import { cn } from "@/lib/utils";

type Props = {
  job: Job;
  onRefresh: () => void;
  onLog: (msg: string) => void;
};

function plural(n: number, one: string, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`;
}

/** "[inferred from JD]" → "Inferred from the job description". */
function tagLabel(tag: string | undefined): string | null {
  const t = (tag ?? "").replace(/^\[|\]$/g, "").replace(/\bJD\b/g, "the job description").trim();
  if (!t) return null;
  return t.charAt(0).toUpperCase() + t.slice(1);
}

function fitBadge(fit: string | undefined): { label: string; tone: "success" | "warn" | "neutral" } | null {
  const f = (fit ?? "").toLowerCase().trim();
  if (!f) return null;
  if (f === "strong") return { label: "Strong fit", tone: "success" };
  if (f === "partial" || f === "moderate" || f === "medium") return { label: "Partial fit", tone: "warn" };
  if (f === "weak") return { label: "Weak fit", tone: "neutral" };
  return { label: humanizeKey(f), tone: "neutral" };
}

export function InterviewPrepPanel({ job, onRefresh, onLog }: Props) {
  const [running, setRunning] = useState(false);
  const prep: InterviewPrepPayload | null | undefined = job.interview_prep;
  const hasPrep = Boolean(prep?.generated_at || prep?.markdown);
  const questions = prep?.likely_questions ?? [];
  const stars = prep?.star_mapping ?? [];
  const gaps = (prep?.gaps_to_address ?? []).filter(Boolean);

  const runPrep = async () => {
    if (running) return;
    setRunning(true);
    onLog("Generating interview prep…");
    try {
      const result = await api.interviewPrep(job.id);
      const nQ = result.likely_questions?.length ?? 0;
      const nGaps = result.gaps_to_address?.length ?? 0;
      onLog(`Interview prep ready · ${plural(nQ, "question")} · ${plural(nGaps, "gap")}`);
      onRefresh();
    } catch (e) {
      onLog(String(e));
    } finally {
      setRunning(false);
    }
  };

  if (!hasPrep) {
    return (
      <EmptyState
        icon={<MessagesSquare className="h-4 w-4" />}
        title="No interview prep yet"
        description="Likely questions, STAR stories and gaps to prepare. Generate it after Qualify, so your strengths and gaps shape the stories."
        action={
          <Button
            variant="primary"
            icon={<Sparkles className="h-3.5 w-3.5" />}
            loading={running}
            onClick={() => void runPrep()}
          >
            {running ? "Generating…" : "Generate prep"}
          </Button>
        }
      />
    );
  }

  const summary = [
    questions.length ? plural(questions.length, "likely question") : null,
    stars.length ? plural(stars.length, "STAR story", "STAR stories") : null,
    gaps.length ? plural(gaps.length, "gap") : null,
    prep?.generated_at ? `Updated ${formatDay(prep.generated_at)}` : null,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs tabular-nums text-muted">{summary || "Draft prep pack"}</p>
        <Button
          variant="secondary"
          size="sm"
          icon={<RefreshCw className="h-3.5 w-3.5" />}
          loading={running}
          onClick={() => void runPrep()}
        >
          {running ? "Regenerating…" : "Regenerate"}
        </Button>
      </div>

      {prep?.process_overview ? (
        <Section title="Interview process">
          <p className="max-w-[75ch] text-sm leading-relaxed text-body">{prep.process_overview}</p>
        </Section>
      ) : null}

      {questions.length > 0 ? (
        <Section title="Likely questions" count={questions.length}>
          <CollapsibleList
            noun="questions"
            items={questions.map((q, i) => {
              const meta = [q.audience, tagLabel(q.tag)].filter(Boolean).join(" · ");
              return (
                <li key={`${q.question ?? ""}-${i}`} className="px-3 py-2.5">
                  <p className="text-sm font-medium leading-snug text-heading">{q.question}</p>
                  {meta ? <p className="mt-0.5 text-[11px] text-muted">{meta}</p> : null}
                  {q.answer_angle ? (
                    <p className="mt-1.5 max-w-[75ch] text-xs leading-relaxed text-body">
                      <span className="font-medium text-heading">How to answer: </span>
                      {q.answer_angle}
                    </p>
                  ) : null}
                </li>
              );
            })}
          />
        </Section>
      ) : null}

      {stars.length > 0 ? (
        <Section title="STAR stories" count={stars.length}>
          <CollapsibleList
            noun="stories"
            items={stars.map((s, i) => {
              const fit = fitBadge(s.fit);
              const meta = [s.audience, s.story_title ? s.topic : null].filter(Boolean).join(" · ");
              const noGap = /^none\b/i.test(s.gap_note ?? "");
              const gapText = (s.gap_note ?? "").replace(/^none\s*[—–:-]?\s*/i, "").trim();
              return (
                <li key={`${s.story_title ?? s.topic ?? ""}-${i}`} className="px-3 py-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <p className="min-w-0 text-sm font-medium leading-snug text-heading">
                      {s.story_title || s.topic || "Story"}
                    </p>
                    {fit ? <Badge tone={fit.tone}>{fit.label}</Badge> : null}
                  </div>
                  {meta ? <p className="mt-0.5 text-[11px] text-muted">{meta}</p> : null}
                  {s.cv_anchor ? (
                    <p className="mt-1.5 text-xs leading-relaxed text-body">
                      <span className="font-medium text-heading">On your resume: </span>
                      {s.cv_anchor}
                    </p>
                  ) : null}
                  {s.gap_note && (gapText || !noGap) ? (
                    <p
                      className={cn(
                        "mt-1 flex gap-1.5 text-xs leading-relaxed",
                        noGap ? "text-muted" : "text-amber-800 dark:text-amber-300",
                      )}
                    >
                      {noGap ? (
                        <Check aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" />
                      ) : (
                        <TriangleAlert aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      )}
                      <span className="min-w-0">{noGap ? `No gap. ${gapText}` : s.gap_note}</span>
                    </p>
                  ) : null}
                </li>
              );
            })}
          />
        </Section>
      ) : null}

      {gaps.length > 0 ? (
        <Section title="Gaps to address" count={gaps.length}>
          <ul className="space-y-1.5 rounded-xl bg-amber-500/[0.07] p-3 dark:bg-amber-500/10">
            {gaps.map((g, i) => (
              <li key={`${i}-${g}`} className="flex gap-2 text-sm leading-relaxed text-body">
                <TriangleAlert aria-hidden className="mt-[3px] h-3.5 w-3.5 shrink-0 text-amber-500 dark:text-amber-400" />
                <span className="min-w-0">{g}</span>
              </li>
            ))}
          </ul>
        </Section>
      ) : null}

      {prep?.markdown ? (
        <details className="group rounded-xl border border-slate-200/70 dark:border-white/10">
          <summary
            className={cn(
              "flex h-9 cursor-pointer list-none items-center justify-between gap-2 rounded-xl px-3 text-xs font-semibold text-heading outline-none transition-colors",
              "hover:bg-slate-500/[0.04] focus-visible:ring-2 focus-visible:ring-sky-500/40 [&::-webkit-details-marker]:hidden",
            )}
          >
            <span className="flex items-center gap-1.5">
              <FileText aria-hidden className="h-3.5 w-3.5 text-slate-400" />
              Full prep notes
            </span>
            <ChevronDown aria-hidden className="h-3.5 w-3.5 text-slate-400 transition group-open:rotate-180" />
          </summary>
          <div className="max-h-[32rem] overflow-y-auto border-t border-slate-200/70 px-3 py-3 dark:border-white/10">
            <FormattedText text={prep.markdown} />
          </div>
        </details>
      ) : null}
    </div>
  );
}

function Section({ title, count, children }: { title: string; count?: number; children: ReactNode }) {
  return (
    <section aria-label={title}>
      <h3 className="mb-2 flex items-baseline gap-1.5 text-xs font-semibold text-heading">
        {title}
        {count != null ? <span className="font-normal tabular-nums text-muted">{count}</span> : null}
      </h3>
      {children}
    </section>
  );
}

const SHOW_FIRST = 4;

function CollapsibleList({ items, noun }: { items: ReactNode[]; noun: string }) {
  const [open, setOpen] = useState(false);
  const collapsible = items.length > SHOW_FIRST + 1;
  const shown = collapsible && !open ? items.slice(0, SHOW_FIRST) : items;
  return (
    <div>
      <ul className="divide-y divide-slate-200/70 rounded-xl border border-slate-200/70 dark:divide-white/10 dark:border-white/10">
        {shown}
      </ul>
      {collapsible ? (
        <Button
          variant="ghost"
          size="sm"
          className="mt-1"
          aria-expanded={open}
          icon={<ChevronDown className={cn("h-3.5 w-3.5 transition", open && "rotate-180")} />}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? "Show less" : `Show all ${items.length} ${noun}`}
        </Button>
      ) : null}
    </div>
  );
}
