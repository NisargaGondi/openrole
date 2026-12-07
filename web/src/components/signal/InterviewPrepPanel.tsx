"use client";

import { useState } from "react";
import { ChevronDown, Loader2, RefreshCw, Sparkles } from "lucide-react";
import type { InterviewPrepPayload, Job } from "@/lib/types";
import { api } from "@/lib/api";
import { FormattedText } from "@/components/signal/FormattedText";
import { cn } from "@/lib/utils";

type Props = {
  job: Job;
  onRefresh: () => void;
  onLog: (msg: string) => void;
};

export function InterviewPrepPanel({ job, onRefresh, onLog }: Props) {
  const [running, setRunning] = useState(false);
  const prep: InterviewPrepPayload | null | undefined = job.interview_prep;
  const hasPrep = Boolean(prep?.generated_at || prep?.markdown);
  const questions = prep?.likely_questions ?? [];
  const stars = prep?.star_mapping ?? [];

  const runPrep = async () => {
    if (running) return;
    setRunning(true);
    onLog("Generating interview prep pack…");
    try {
      const result = await api.interviewPrep(job.id);
      const nQ = result.likely_questions?.length ?? 0;
      const nGaps = result.gaps_to_address?.length ?? 0;
      onLog(`Interview prep ready · ${nQ} questions · ${nGaps} gaps`);
      onRefresh();
    } catch (e) {
      onLog(String(e));
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-[10px] font-bold uppercase tracking-wide text-muted">Interview prep</p>
          <p className="text-xs text-slate-500">
            Process overview, likely questions, STAR mapping — draft pack only.
          </p>
        </div>
        <button
          type="button"
          onClick={runPrep}
          disabled={running}
          className="btn-primary inline-flex items-center gap-1.5 disabled:opacity-60"
        >
          {running ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : hasPrep ? (
            <RefreshCw className="h-3.5 w-3.5" />
          ) : (
            <Sparkles className="h-3.5 w-3.5" />
          )}
          {running ? "Generating…" : hasPrep ? "Regenerate prep" : "Generate prep"}
        </button>
      </div>

      {!hasPrep ? (
        <p className="text-sm text-muted">
          No prep pack yet. Generate after qualify so gaps and strengths inform STAR mapping.
        </p>
      ) : (
        <div className="glass-nested space-y-3 rounded-2xl p-4 dark:ring-indigo-500/20">
          <div className="flex flex-wrap gap-2">
            <Pill label="Questions" value={questions.length} />
            <Pill label="STAR rows" value={stars.length} />
            <Pill label="Gaps" value={prep?.gaps_to_address?.length ?? 0} />
          </div>
          {prep?.process_overview && (
            <div>
              <p className="text-[10px] font-bold uppercase tracking-wide text-muted">Process</p>
              <p className="mt-1 text-sm text-slate-700 dark:text-slate-200">{prep.process_overview}</p>
            </div>
          )}
          {questions.length > 0 && (
            <div>
              <p className="text-[10px] font-bold uppercase tracking-wide text-muted">
                Likely questions
              </p>
              <ul className="mt-2 space-y-2">
                {questions.map((q, i) => (
                  <li
                    key={`${q.question ?? ""}-${i}`}
                    className="rounded-xl bg-white/60 px-3 py-2 text-sm dark:bg-slate-900/40"
                  >
                    <p className="font-medium text-heading">{q.question}</p>
                    <p className="mt-0.5 text-[11px] text-muted">
                      {[q.audience, q.tag].filter(Boolean).join(" · ")}
                    </p>
                    {q.answer_angle ? (
                      <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
                        Angle: {q.answer_angle}
                      </p>
                    ) : null}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {stars.length > 0 && (
            <div>
              <p className="text-[10px] font-bold uppercase tracking-wide text-muted">STAR mapping</p>
              <ul className="mt-2 space-y-2">
                {stars.map((s, i) => (
                  <li
                    key={`${s.story_title ?? s.topic ?? ""}-${i}`}
                    className="rounded-xl bg-white/60 px-3 py-2 text-sm dark:bg-slate-900/40"
                  >
                    <p className="font-medium text-heading">
                      {s.story_title || s.topic || "Story"}
                    </p>
                    <p className="mt-0.5 text-[11px] text-muted">
                      {[s.audience, s.topic, s.fit].filter(Boolean).join(" · ")}
                    </p>
                    {s.cv_anchor ? (
                      <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
                        CV: {s.cv_anchor}
                      </p>
                    ) : null}
                    {s.gap_note ? (
                      <p className="mt-1 text-xs text-amber-800 dark:text-amber-300">{s.gap_note}</p>
                    ) : null}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {(prep?.gaps_to_address?.length ?? 0) > 0 && (
            <div>
              <p className="text-[10px] font-bold uppercase tracking-wide text-muted">Gaps to address</p>
              <ul className="mt-1 list-disc space-y-0.5 pl-4 text-sm text-amber-800 dark:text-amber-300">
                {prep!.gaps_to_address!.map((g) => (
                  <li key={g}>{g}</li>
                ))}
              </ul>
            </div>
          )}
          {prep?.markdown && (
            <details className="group">
              <summary className="flex cursor-pointer list-none items-center justify-between text-sm font-semibold text-indigo-700">
                Full prep markdown
                <ChevronDown className="h-4 w-4 transition group-open:rotate-180" />
              </summary>
              <div className="mt-2 max-h-64 overflow-y-auto rounded-xl bg-slate-50/80 p-3 text-sm dark:bg-slate-900/40">
                <FormattedText text={prep.markdown} />
              </div>
            </details>
          )}
        </div>
      )}
    </div>
  );
}

function Pill({ label, value }: { label: string; value: string | number }) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full bg-indigo-50 px-2.5 py-1 text-[10px] font-bold",
        "text-indigo-700 dark:bg-indigo-950/40 dark:text-indigo-300",
      )}
    >
      {label}: {value}
    </span>
  );
}
