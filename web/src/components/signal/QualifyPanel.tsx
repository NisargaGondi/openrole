"use client";

import { useState, type ReactNode } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Loader2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import type { EvaluationPayload, Job, MachineSummary } from "@/lib/types";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { FormattedText } from "@/components/signal/FormattedText";

type Props = {
  job: Job;
  onRefresh: () => void;
  onLog: (msg: string) => void;
};

function softGapsFrom(evaluation: EvaluationPayload | null | undefined): string[] {
  if (!evaluation) return [];
  const ms = evaluation.machine_summary;
  return listOf(ms?.soft_gaps);
}

function hardStopsFrom(evaluation: EvaluationPayload | null | undefined): string[] {
  if (!evaluation) return [];
  const top = listOf(evaluation.hard_stops);
  if (top.length) return top;
  return listOf(evaluation.machine_summary?.hard_stops);
}

function listOf(v: string[] | undefined | null): string[] {
  return Array.isArray(v) ? v.filter(Boolean) : [];
}

function decisionFrom(evaluation: EvaluationPayload | null | undefined): string | null {
  if (!evaluation) return null;
  return (
    evaluation.machine_summary?.final_decision ||
    evaluation.triage ||
    null
  );
}

function scoreFrom(evaluation: EvaluationPayload | null | undefined): number | null {
  if (!evaluation) return null;
  const s = evaluation.score ?? evaluation.machine_summary?.score;
  return typeof s === "number" && !Number.isNaN(s) ? s : null;
}

function legitimacyFrom(evaluation: EvaluationPayload | null | undefined): string | null {
  if (!evaluation) return null;
  return evaluation.legitimacy_tier || evaluation.machine_summary?.legitimacy_tier || null;
}

function workAuthFrom(evaluation: EvaluationPayload | null | undefined): string | null {
  if (!evaluation) return null;
  return evaluation.work_auth || evaluation.machine_summary?.work_auth || null;
}

function scoreTone(score: number | null) {
  if (score == null) return "text-slate-500";
  if (score >= 4) return "text-emerald-600 dark:text-emerald-400";
  if (score >= 3) return "text-amber-600 dark:text-amber-400";
  return "text-red-600 dark:text-red-400";
}

function decisionTone(decision: string | null) {
  if (!decision) return "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300";
  const d = decision.toLowerCase();
  if (d.includes("apply") || d === "pass") {
    return "bg-emerald-50 text-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300";
  }
  if (d.includes("research") || d === "marginal") {
    return "bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-300";
  }
  if (d.includes("skip") || d === "fail" || d.includes("discard")) {
    return "bg-red-50 text-red-800 dark:bg-red-950/40 dark:text-red-300";
  }
  return "bg-indigo-50 text-indigo-800 dark:bg-indigo-950/40 dark:text-indigo-300";
}

function livenessTone(status: string | undefined) {
  if (status === "active") {
    return "bg-emerald-50 text-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300";
  }
  if (status === "expired") {
    return "bg-red-50 text-red-800 dark:bg-red-950/40 dark:text-red-300";
  }
  return "bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-300";
}

function LivenessIcon({ status }: { status: string | undefined }) {
  if (status === "active") return <CheckCircle2 className="h-3.5 w-3.5" />;
  if (status === "expired") return <XCircle className="h-3.5 w-3.5" />;
  return <AlertTriangle className="h-3.5 w-3.5" />;
}

function formatWorkAuth(raw: string | null): string {
  if (!raw) return "—";
  const map: Record<string, string> = {
    sponsors: "Sponsors",
    not_needed: "Not needed",
    unstated: "Unstated",
    no_sponsorship: "No sponsorship (soft warning)",
  };
  return map[raw] ?? raw.replace(/_/g, " ");
}

export function QualifyPanel({ job, onRefresh, onLog }: Props) {
  const [running, setRunning] = useState(false);
  const [deepRunning, setDeepRunning] = useState(false);
  const [overrideHardStops, setOverrideHardStops] = useState(false);
  const evaluation = job.evaluation ?? null;
  const liveness = job.liveness ?? null;
  const score = scoreFrom(evaluation);
  const decision = decisionFrom(evaluation);
  const legitimacy = legitimacyFrom(evaluation);
  const workAuth = workAuthFrom(evaluation);
  const hardStops = hardStopsFrom(evaluation);
  const softGaps = softGapsFrom(evaluation);
  const ms: MachineSummary | null | undefined = evaluation?.machine_summary;
  const evalError = evaluation?.error?.trim() || null;
  const hasEval = Boolean(
    !evalError && (evaluation?.evaluated_at || score != null || decision),
  );
  const livenessReason = liveness?.results?.[0]?.reason || liveness?.reason || "";
  const preferBrowser =
    livenessReason.includes("browser_disabled") ||
    (job.source_url || "").toLowerCase().includes("linkedin.com");

  const runEvaluate = async () => {
    if (running) return;
    setRunning(true);
    onLog(
      overrideHardStops
        ? "Re-running qualify (override hard stops)…"
        : preferBrowser
          ? "Running liveness (browser) + evaluate…"
          : "Running liveness + evaluate…",
    );
    try {
      const result = await api.evaluateJob(job.id, {
        override_hard_stops: overrideHardStops,
        run_liveness_first: true,
        use_browser: preferBrowser ? true : undefined,
      });
      if (result.error) {
        onLog(`Evaluate failed: ${result.error}`);
      } else {
        const s = result.score ?? result.machine_summary?.score;
        const d = result.machine_summary?.final_decision ?? result.triage;
        onLog(
          s != null
            ? `Qualified: ${s}/5 · ${d ?? "done"}`
            : `Qualified · ${d ?? "evaluation saved"}`,
        );
      }
      onRefresh();
    } catch (e) {
      onLog(String(e));
    } finally {
      setRunning(false);
    }
  };

  const runDeepEvaluate = async () => {
    if (deepRunning || running) return;
    setDeepRunning(true);
    onLog("Deep evaluate (career-ops A–G style report)…");
    try {
      const result = await api.deepEvaluateJob(job.id, {
        override_hard_stops: overrideHardStops,
        run_liveness_first: true,
        use_browser: preferBrowser ? true : undefined,
      });
      if (result.error) {
        onLog(`Deep evaluate failed: ${result.error}`);
      } else {
        onLog(
          `Deep report saved · score ${result.score ?? result.machine_summary?.score ?? "—"}/5`,
        );
      }
      onRefresh();
    } catch (e) {
      onLog(String(e));
    } finally {
      setDeepRunning(false);
    }
  };

  return (
    <div className="space-y-3">
      {evalError && (
        <div className="rounded-2xl border border-red-200/80 bg-red-50/80 px-4 py-3 dark:border-red-500/30 dark:bg-red-950/30">
          <p className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-red-700 dark:text-red-300">
            <XCircle className="h-3.5 w-3.5" /> Evaluation failed
          </p>
          <p className="mt-2 text-sm text-red-900 dark:text-red-200">{evalError}</p>
          <p className="mt-2 text-[10px] text-red-800/80 dark:text-red-200/70">
            Re-run Evaluate to populate Score / Decision / Legitimacy.
          </p>
        </div>
      )}

      {!hasEval && !liveness && !evalError ? (
        <p className="text-sm text-muted">
          No qualification yet. Run <strong>Evaluate</strong> to check posting liveness and score
          fit (A–G / Machine Summary). Sponsorship gaps appear as warnings, not hard stops.
        </p>
      ) : (hasEval || liveness) && !evalError ? (
        <div className="glass-nested rounded-2xl p-4 dark:ring-indigo-500/20">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div>
              <p className="text-[10px] font-bold uppercase tracking-wide text-muted">Fit score</p>
              <p className={cn("mt-0.5 text-3xl font-extrabold tabular-nums", scoreTone(score))}>
                {score != null ? (
                  <>
                    {Number.isInteger(score) ? score : score.toFixed(1)}
                    <span className="text-base font-semibold text-muted">/5</span>
                  </>
                ) : (
                  <span className="text-xl font-semibold text-muted">—</span>
                )}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              {decision && (
                <span
                  className={cn(
                    "inline-flex items-center rounded-full px-2.5 py-1 text-[10px] font-bold uppercase tracking-wide",
                    decisionTone(decision),
                  )}
                >
                  {decision}
                </span>
              )}
              {evaluation?.triage && evaluation.triage !== decision && (
                <span className="inline-flex items-center rounded-full bg-slate-100 px-2.5 py-1 text-[10px] font-bold uppercase tracking-wide text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                  {evaluation.triage}
                </span>
              )}
            </div>
          </div>

          <dl className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <MetaCell
              label="Legitimacy"
              value={legitimacy ?? "—"}
              icon={
                legitimacy?.toLowerCase().includes("high") ? (
                  <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" />
                ) : legitimacy?.toLowerCase().includes("suspicious") ? (
                  <ShieldAlert className="h-3.5 w-3.5 text-red-500" />
                ) : (
                  <ShieldAlert className="h-3.5 w-3.5 text-amber-500" />
                )
              }
            />
            <MetaCell label="Work auth" value={formatWorkAuth(workAuth)} />
            <MetaCell
              label="Liveness"
              value={
                <span
                  className={cn(
                    "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-bold capitalize",
                    livenessTone(liveness?.status),
                  )}
                >
                  <LivenessIcon status={liveness?.status} />
                  {liveness?.status ?? "not checked"}
                </span>
              }
            />
          </dl>

          {liveness?.checked_at && (
            <p className="mt-2 text-[10px] text-muted">
              Liveness checked {formatWhen(liveness.checked_at)}
              {liveness.results?.[0]?.reason ? ` · ${liveness.results[0].reason}` : null}
            </p>
          )}
          {evaluation?.evaluated_at && (
            <p className="mt-1 text-[10px] text-muted">
              Evaluated {formatWhen(evaluation.evaluated_at)}
              {ms?.next_action ? ` · Next: ${ms.next_action}` : null}
            </p>
          )}
        </div>
      ) : null}

      {hardStops.length > 0 && (
        <div className="rounded-2xl border border-red-200/80 bg-red-50/80 px-4 py-3 dark:border-red-500/30 dark:bg-red-950/30">
          <p className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-red-700 dark:text-red-300">
            <XCircle className="h-3.5 w-3.5" /> Hard stops
          </p>
          <ul className="mt-2 space-y-1.5 text-sm text-red-900 dark:text-red-200">
            {hardStops.map((s) => (
              <li key={s} className="flex gap-2">
                <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-red-500" />
                <span>{s}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {softGaps.length > 0 && (
        <div className="rounded-2xl border border-amber-200/80 bg-amber-50/80 px-4 py-3 dark:border-amber-500/30 dark:bg-amber-950/30">
          <p className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-amber-800 dark:text-amber-300">
            <AlertTriangle className="h-3.5 w-3.5" /> Soft gaps (warnings)
          </p>
          <ul className="mt-2 space-y-1.5 text-sm text-amber-950 dark:text-amber-100">
            {softGaps.map((s) => (
              <li key={s} className="flex gap-2">
                <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500" />
                <span>{s}</span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-[10px] text-amber-800/80 dark:text-amber-200/70">
            Sponsorship is a soft warning — confirm CPT/OPT path before applying.
          </p>
        </div>
      )}

      {ms?.top_strengths && ms.top_strengths.length > 0 && (
        <div className="glass-nested rounded-2xl px-4 py-3">
          <p className="text-xs font-bold uppercase tracking-wide text-muted">Top strengths</p>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-body">
            {ms.top_strengths.slice(0, 5).map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
        </div>
      )}

      {evaluation?.report_markdown && (
        <details className="group glass-nested rounded-2xl dark:ring-indigo-500/20">
          <summary className="flex cursor-pointer list-none items-center justify-between px-4 py-3 text-sm font-semibold text-indigo-700 dark:text-indigo-300">
            Full evaluation report
            <ChevronDown className="h-4 w-4 transition group-open:rotate-180" />
          </summary>
          <div className="max-h-72 overflow-y-auto border-t border-indigo-50 px-4 pb-4 pt-2 dark:border-indigo-500/20">
            <FormattedText text={evaluation.report_markdown} />
          </div>
        </details>
      )}

      <div className="flex flex-wrap items-center gap-3 pt-1">
        <button
          type="button"
          onClick={runEvaluate}
          disabled={running || deepRunning}
          className="btn-primary inline-flex items-center gap-1.5 text-sm disabled:opacity-60"
        >
          {running ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <RefreshCw className="h-4 w-4" />
          )}
          {running ? "Evaluating…" : hasEval ? "Re-run evaluate" : "Evaluate"}
        </button>
        <button
          type="button"
          onClick={runDeepEvaluate}
          disabled={running || deepRunning}
          className="inline-flex items-center gap-1.5 rounded-full border border-indigo-200 bg-white px-4 py-2 text-sm font-semibold text-indigo-700 hover:bg-indigo-50 disabled:opacity-60 dark:border-indigo-500/30 dark:bg-slate-900 dark:text-indigo-200"
        >
          {deepRunning ? <Loader2 className="h-4 w-4 animate-spin" /> : <ShieldCheck className="h-4 w-4" />}
          {deepRunning ? "Deep eval…" : "Deep evaluate (career-ops)"}
        </button>
        <label className="flex cursor-pointer items-center gap-2 text-xs text-muted">
          <input
            type="checkbox"
            checked={overrideHardStops}
            onChange={(e) => setOverrideHardStops(e.target.checked)}
            className="rounded border-indigo-300"
            disabled={running || deepRunning}
          />
          Override hard stops
        </label>
      </div>
    </div>
  );
}

function MetaCell({
  label,
  value,
  icon,
}: {
  label: string;
  value: ReactNode;
  icon?: ReactNode;
}) {
  return (
    <div>
      <dt className="text-[10px] font-bold uppercase tracking-wide text-muted">{label}</dt>
      <dd className="mt-1 flex items-center gap-1.5 text-sm font-semibold text-heading">
        {icon}
        {value}
      </dd>
    </div>
  );
}

function formatWhen(iso: string): string {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}
