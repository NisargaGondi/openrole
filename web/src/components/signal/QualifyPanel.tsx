"use client";

import { useState, type ComponentType } from "react";
import {
  Ban,
  Check,
  ChevronDown,
  CircleCheck,
  CircleDashed,
  CircleHelp,
  CircleX,
  ClipboardCheck,
  FileText,
  Play,
  RefreshCw,
  ScanSearch,
  ShieldAlert,
  ShieldCheck,
  ShieldQuestion,
  ShieldX,
  Signpost,
  TriangleAlert,
} from "lucide-react";
import type { EvaluationPayload, Job, LivenessPayload, MachineSummary } from "@/lib/types";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { FormattedText, formatDateTime, formatDay, humanizeKey } from "@/components/signal/FormattedText";
import { Badge, Button, EmptyState } from "@/components/signal/ui";

type Props = {
  job: Job;
  onRefresh: () => void;
  onLog: (msg: string) => void;
};

type Icon = ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
type BadgeTone = "neutral" | "info" | "success" | "warn" | "danger" | "violet";

function listOf(v: string[] | undefined | null): string[] {
  return Array.isArray(v) ? v.filter(Boolean) : [];
}

function softGapsFrom(evaluation: EvaluationPayload | null | undefined): string[] {
  if (!evaluation) return [];
  return listOf(evaluation.machine_summary?.soft_gaps);
}

function hardStopsFrom(evaluation: EvaluationPayload | null | undefined): string[] {
  if (!evaluation) return [];
  const top = listOf(evaluation.hard_stops);
  if (top.length) return top;
  return listOf(evaluation.machine_summary?.hard_stops);
}

function decisionFrom(evaluation: EvaluationPayload | null | undefined): string | null {
  if (!evaluation) return null;
  return evaluation.machine_summary?.final_decision || evaluation.triage || null;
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

function formatScore(score: number): string {
  return Number.isInteger(score) ? String(score) : score.toFixed(1);
}

/** Qualify score (0–5): 4.0+ emerald, 3.5+ amber, otherwise slate. */
function fitVerdict(score: number | null) {
  if (score == null) {
    return { label: "Not scored yet", text: "text-muted", bar: "bg-slate-400" };
  }
  if (score >= 4) {
    return { label: "Strong fit", text: "text-emerald-600 dark:text-emerald-400", bar: "bg-emerald-500" };
  }
  if (score >= 3.5) {
    return { label: "Moderate fit", text: "text-amber-600 dark:text-amber-400", bar: "bg-amber-500" };
  }
  return { label: "Weak fit", text: "text-slate-600 dark:text-slate-300", bar: "bg-slate-400 dark:bg-slate-500" };
}

/** Plain label for final_decision / triage values ("discourage", "worth_it", "PASS", …). */
function decisionInfo(
  raw: string | null | undefined,
): { label: string; tone: BadgeTone; detail?: string } | null {
  if (!raw?.trim()) return null;
  const [head, ...rest] = raw.trim().split(/\s+[—–]\s+|\s+-\s+/);
  const detail = rest.join(" — ").trim();
  const extra = detail ? { detail: detail.charAt(0).toUpperCase() + detail.slice(1) } : {};
  const key = head.toLowerCase().replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim();
  switch (key) {
    case "apply now":
      return { label: "Apply now", tone: "success", ...extra };
    case "apply":
      return { label: "Apply", tone: "success", ...extra };
    case "worth it":
    case "worth it apply":
    case "worth applying":
      return { label: "Worth applying", tone: "success", ...extra };
    case "pass":
      return { label: "Passed screen", tone: "success", ...extra };
    case "selective":
    case "selective apply":
      return { label: "Apply selectively", tone: "warn", ...extra };
    case "marginal":
      return { label: "Borderline screen", tone: "warn", ...extra };
    case "research":
    case "research first":
      return { label: "Research first", tone: "warn", ...extra };
    case "discourage":
      return { label: "Not recommended", tone: "neutral", ...extra };
    case "discard":
    case "do not apply":
    case "skip":
      return { label: "Skip", tone: "danger", ...extra };
    case "fail":
      return { label: "Failed screen", tone: "danger", ...extra };
    default:
      return { label: humanizeKey(head), tone: "info", ...extra };
  }
}

const TONE_TEXT = {
  success: "text-emerald-600 dark:text-emerald-400",
  warn: "text-amber-600 dark:text-amber-400",
  danger: "text-rose-600 dark:text-rose-400",
  muted: "text-slate-400",
} as const;

function legitimacyInfo(raw: string | null): { label: string; icon: Icon; cls: string } {
  const v = (raw ?? "").toLowerCase();
  if (!v) return { label: "Unknown", icon: ShieldQuestion, cls: TONE_TEXT.muted };
  if (v.includes("high")) return { label: "High confidence", icon: ShieldCheck, cls: TONE_TEXT.success };
  if (v.includes("suspicious")) return { label: "Suspicious", icon: ShieldX, cls: TONE_TEXT.danger };
  if (v.includes("caution")) return { label: "Proceed with caution", icon: ShieldAlert, cls: TONE_TEXT.warn };
  return { label: humanizeKey(raw), icon: ShieldAlert, cls: TONE_TEXT.warn };
}

function workAuthInfo(raw: string | null): { label: string; icon: Icon; cls: string; hint?: string } {
  switch (raw) {
    case null:
    case "":
      return { label: "Unknown", icon: CircleDashed, cls: TONE_TEXT.muted };
    case "sponsors":
      return { label: "Sponsors visas", icon: CircleCheck, cls: TONE_TEXT.success };
    case "not_needed":
      return { label: "Not needed", icon: CircleCheck, cls: TONE_TEXT.success };
    case "unstated":
      return { label: "Not stated", icon: CircleHelp, cls: TONE_TEXT.muted };
    case "no_sponsorship":
      return { label: "No sponsorship", icon: TriangleAlert, cls: TONE_TEXT.warn, hint: "A gap, not a dealbreaker" };
    default:
      return { label: humanizeKey(raw), icon: CircleHelp, cls: TONE_TEXT.muted };
  }
}

/** Plain-language reason for a liveness result (raw codes stay in the tooltip). */
function livenessReason(result: { code?: string; reason?: string } | undefined, fallback?: string): string | null {
  const code = result?.code ?? "";
  const reason = result?.reason || fallback || "";
  if (code === "apply_control_visible") return "Apply button found on the page";
  if (/_api_ok$/.test(code)) return "Listed on the company's job board";
  if (/_api_gone$/.test(code) || code === "ashby_api_unlisted") return "No longer on the job board";
  if (code === "no_apply_control") return "Page loads, but has no apply button";
  if (code === "no_api" || reason.includes("browser_disabled")) return "Needs a browser check to confirm";
  if (code === "navigation_error") return "Couldn't load the posting";
  if (code === "blocked_host" || code === "access_blocked") return "The site blocked the check";
  if (code === "redirected_off_posting") return "Redirected away from the posting";
  if (code === "server_error") return "The site returned an error";
  if (!reason) return null;
  if (/^[a-z0-9]+(?:_[a-z0-9]+)+$/.test(reason)) return humanizeKey(reason);
  return reason.length > 80 ? "See details" : reason;
}

function livenessInfo(liveness: LivenessPayload | null): {
  label: string;
  icon: Icon;
  cls: string;
  hint?: string;
  title?: string;
} {
  const status = liveness?.status;
  const result = liveness?.results?.[0];
  const reason = livenessReason(result, liveness?.reason);
  const checked = liveness?.checked_at ? `Checked ${formatDay(liveness.checked_at)}` : null;
  const hint = [reason, checked].filter(Boolean).join(" · ") || undefined;
  const raw = result?.reason || liveness?.reason || liveness?.error;
  const title = [liveness?.checked_at ? `Checked ${formatDateTime(liveness.checked_at)}` : null, raw]
    .filter(Boolean)
    .join("\n");
  if (!liveness || !status) return { label: "Not checked", icon: CircleDashed, cls: TONE_TEXT.muted, hint, title };
  if (status === "active") return { label: "Yes", icon: CircleCheck, cls: TONE_TEXT.success, hint, title };
  if (status === "expired") return { label: "No, it was taken down", icon: CircleX, cls: TONE_TEXT.danger, hint, title };
  if (status === "uncertain") return { label: "Not confirmed", icon: CircleHelp, cls: TONE_TEXT.warn, hint, title };
  return { label: humanizeKey(status), icon: CircleHelp, cls: TONE_TEXT.warn, hint, title };
}

/** First sentence of the recommendation (cut near 200 characters if it runs long). */
function leadSentence(text: string): string {
  const t = text.trim();
  const m = /^(.{20,}?[.!?])\s+(?=[A-Z(])/.exec(t);
  let lead = m ? m[1] : t;
  if (lead.length > 220) {
    const cut = lead.slice(0, 200);
    lead = `${cut.slice(0, cut.lastIndexOf(" ")).replace(/[\s,;:—–-]+$/, "")}…`;
  }
  return lead;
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
  const strengths = listOf(ms?.top_strengths);
  const evalError = evaluation?.error?.trim() || null;
  const hasEval = Boolean(!evalError && (evaluation?.evaluated_at || score != null || decision));
  const livenessReasonRaw = liveness?.results?.[0]?.reason || liveness?.reason || "";
  const preferBrowser =
    livenessReasonRaw.includes("browser_disabled") ||
    (job.source_url || "").toLowerCase().includes("linkedin.com");

  const runEvaluate = async () => {
    if (running) return;
    setRunning(true);
    onLog(
      overrideHardStops
        ? "Re-evaluating and overriding dealbreakers…"
        : preferBrowser
          ? "Checking the posting in a browser and evaluating fit…"
          : "Checking the posting and evaluating fit…",
    );
    try {
      const result = await api.evaluateJob(job.id, {
        override_hard_stops: overrideHardStops,
        run_liveness_first: true,
        use_browser: preferBrowser ? true : undefined,
      });
      if (result.error) {
        onLog(`Evaluation failed: ${result.error}`);
      } else {
        const s = result.score ?? result.machine_summary?.score;
        const d = decisionInfo(result.machine_summary?.final_decision ?? result.triage)?.label;
        onLog(s != null ? `Qualified: ${s}/5 · ${d ?? "done"}` : `Qualified · ${d ?? "evaluation saved"}`);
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
    onLog("Running a deep evaluation…");
    try {
      const result = await api.deepEvaluateJob(job.id, {
        override_hard_stops: overrideHardStops,
        run_liveness_first: true,
        use_browser: preferBrowser ? true : undefined,
      });
      if (result.error) {
        onLog(`Deep evaluation failed: ${result.error}`);
      } else {
        onLog(`Deep evaluation saved · ${result.score ?? result.machine_summary?.score ?? "no score"}/5`);
      }
      onRefresh();
    } catch (e) {
      onLog(String(e));
    } finally {
      setDeepRunning(false);
    }
  };

  const busy = running || deepRunning;
  const overrideToggle = (
    <label className="inline-flex h-7 cursor-pointer items-center gap-2 text-xs text-muted has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-60">
      <input
        type="checkbox"
        checked={overrideHardStops}
        onChange={(e) => setOverrideHardStops(e.target.checked)}
        disabled={busy}
        className="h-3.5 w-3.5 rounded border-slate-300 accent-sky-600 focus-visible:ring-2 focus-visible:ring-sky-500/40"
      />
      Override dealbreakers
    </label>
  );
  const deepButton = (
    <Button
      variant="ghost"
      icon={<ScanSearch className="h-3.5 w-3.5" />}
      loading={deepRunning}
      disabled={running}
      onClick={() => void runDeepEvaluate()}
      title="A slower, more thorough report"
    >
      {deepRunning ? "Running deep evaluation…" : "Deep evaluate"}
    </Button>
  );

  if (!hasEval && !liveness && !evalError) {
    return (
      <EmptyState
        icon={<ClipboardCheck className="h-4 w-4" />}
        title="Not qualified yet"
        description="Evaluate checks that the posting is still open and scores how well you fit. Sponsorship shows up as a gap, never a dealbreaker."
        action={
          <div className="flex flex-col items-center gap-2">
            <div className="flex flex-wrap items-center justify-center gap-2">
              <Button
                variant="primary"
                icon={<Play className="h-3.5 w-3.5" />}
                loading={running}
                disabled={deepRunning}
                onClick={() => void runEvaluate()}
              >
                {running ? "Evaluating…" : "Evaluate"}
              </Button>
              {deepButton}
            </div>
            {overrideToggle}
          </div>
        }
      />
    );
  }

  const verdict = fitVerdict(score);
  const decisionBadge = decisionInfo(decision);
  const triageBadge =
    evaluation?.triage && evaluation.triage !== decision ? decisionInfo(evaluation.triage) : null;
  const legit = legitimacyInfo(legitimacy);
  const auth = workAuthInfo(workAuth);
  const live = livenessInfo(liveness);

  return (
    <div className="space-y-3">
      {evalError ? (
        <div role="alert" className="rounded-xl bg-rose-500/[0.07] p-3 dark:bg-rose-500/10">
          <p className="flex items-center gap-1.5 text-sm font-semibold text-rose-700 dark:text-rose-300">
            <CircleX aria-hidden className="h-3.5 w-3.5" />
            Evaluation failed
          </p>
          <p className="mt-1 break-words text-xs text-rose-900 dark:text-rose-200">{evalError}</p>
          <p className="mt-1 text-xs text-muted">Run it again to get a score and a verdict.</p>
        </div>
      ) : null}

      {!evalError ? (
        <section className="glass-nested rounded-2xl p-4" aria-label="Qualify summary">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="flex flex-wrap items-baseline gap-x-2">
                {score != null ? (
                  <span className="tabular-nums">
                    <span className={cn("text-3xl font-semibold tracking-tight", verdict.text)}>
                      {formatScore(score)}
                    </span>
                    <span className="ml-1 text-sm text-muted">/ 5</span>
                  </span>
                ) : null}
                <span className="text-base font-semibold text-heading">{verdict.label}</span>
              </p>
              {score != null ? (
                <div
                  className="mt-2 h-1.5 w-32 overflow-hidden rounded-full bg-slate-500/15"
                  role="meter"
                  aria-label="Fit score"
                  aria-valuemin={0}
                  aria-valuemax={5}
                  aria-valuenow={score}
                >
                  <div
                    className={cn("h-full rounded-full", verdict.bar)}
                    style={{ width: `${Math.max(0, Math.min(100, (score / 5) * 100))}%` }}
                  />
                </div>
              ) : null}
            </div>
            {decisionBadge || triageBadge ? (
              <div className="flex flex-wrap items-center gap-1.5">
                {decisionBadge ? (
                  <Badge tone={decisionBadge.tone} title={decision ?? undefined} className="h-6 px-2.5 text-[11px]">
                    {decisionBadge.label}
                  </Badge>
                ) : null}
                {triageBadge ? (
                  <Badge tone={triageBadge.tone} title={evaluation?.triage ?? undefined} className="h-6 px-2.5 text-[11px]">
                    {triageBadge.label}
                  </Badge>
                ) : null}
              </div>
            ) : null}
          </div>
          {decisionBadge?.detail ? <p className="mt-2 text-xs text-body">{decisionBadge.detail}</p> : null}
          {evaluation?.evaluated_at ? (
            <p className="mt-2 text-xs text-muted">Evaluated {formatDateTime(evaluation.evaluated_at)}</p>
          ) : null}

          <dl className="mt-4 grid grid-cols-1 gap-3 border-t border-slate-200/70 pt-3 sm:grid-cols-3 dark:border-white/10">
            <Fact label="Legitimacy" value={legit.label} icon={legit.icon} iconClass={legit.cls} />
            <Fact
              label="Work authorization"
              value={auth.label}
              icon={auth.icon}
              iconClass={auth.cls}
              hint={auth.hint}
            />
            <Fact
              label="Posting still open"
              value={live.label}
              icon={live.icon}
              iconClass={live.cls}
              hint={live.hint}
              title={live.title}
            />
          </dl>

          {ms?.next_action ? <NextStep text={ms.next_action} /> : null}
        </section>
      ) : null}

      <ReportList title="Dealbreakers" items={hardStops} tone="danger" icon={Ban} />
      <ReportList
        title="Gaps"
        items={softGaps}
        tone="warn"
        icon={TriangleAlert}
        note="Sponsorship counts as a gap, not a dealbreaker. Confirm your CPT or OPT path before you apply."
      />
      <ReportList title="Strengths" items={strengths} tone="success" icon={Check} />

      {evaluation?.report_markdown ? (
        <details className="group rounded-xl border border-slate-200/70 dark:border-white/10">
          <summary
            className={cn(
              "flex h-9 cursor-pointer list-none items-center justify-between gap-2 rounded-xl px-3 text-xs font-semibold text-heading outline-none transition-colors",
              "hover:bg-slate-500/[0.04] focus-visible:ring-2 focus-visible:ring-sky-500/40 [&::-webkit-details-marker]:hidden",
            )}
          >
            <span className="flex items-center gap-1.5">
              <FileText aria-hidden className="h-3.5 w-3.5 text-slate-400" />
              Full evaluation report
            </span>
            <ChevronDown aria-hidden className="h-3.5 w-3.5 text-slate-400 transition group-open:rotate-180" />
          </summary>
          <div className="max-h-[28rem] overflow-y-auto border-t border-slate-200/70 px-3 py-3 dark:border-white/10">
            <FormattedText text={evaluation.report_markdown} />
          </div>
        </details>
      ) : null}

      <div className="flex flex-wrap items-center gap-2 pt-1">
        <Button
          variant="secondary"
          icon={<RefreshCw className="h-3.5 w-3.5" />}
          loading={running}
          disabled={deepRunning}
          onClick={() => void runEvaluate()}
        >
          {running ? "Evaluating…" : evalError ? "Try again" : hasEval ? "Re-evaluate" : "Evaluate"}
        </Button>
        {deepButton}
        {overrideToggle}
      </div>
    </div>
  );
}

function Fact({
  label,
  value,
  icon: IconCmp,
  iconClass,
  hint,
  title,
}: {
  label: string;
  value: string;
  icon: Icon;
  iconClass: string;
  hint?: string;
  title?: string;
}) {
  return (
    <div className="min-w-0" title={title || undefined}>
      <dt className="text-[11px] text-muted">{label}</dt>
      <dd className="mt-0.5 flex items-center gap-1.5 text-sm font-medium text-heading">
        <IconCmp aria-hidden className={cn("h-3.5 w-3.5 shrink-0", iconClass)} />
        <span className="truncate">{value}</span>
      </dd>
      {hint ? <dd className="mt-0.5 text-[11px] leading-snug text-muted">{hint}</dd> : null}
    </div>
  );
}

function NextStep({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const lead = leadSentence(text);
  const more = lead !== text.trim();
  return (
    <div className="mt-3 border-t border-slate-200/70 pt-3 dark:border-white/10">
      <p className="flex items-center gap-1.5 text-[11px] text-muted">
        <Signpost aria-hidden className="h-3.5 w-3.5 text-sky-600 dark:text-sky-400" />
        Recommended next step
      </p>
      <p className="mt-1 max-w-[75ch] text-sm leading-relaxed text-body">{open ? text : lead}</p>
      {more ? (
        <Button
          variant="ghost"
          size="sm"
          className="-ml-2.5 mt-0.5"
          aria-expanded={open}
          icon={<ChevronDown className={cn("h-3.5 w-3.5 transition", open && "rotate-180")} />}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? "Show less" : "Show more"}
        </Button>
      ) : null}
    </div>
  );
}

const LIST_TONES = {
  danger: {
    box: "bg-rose-500/[0.06] dark:bg-rose-500/10",
    title: "text-rose-700 dark:text-rose-300",
    icon: "text-rose-500 dark:text-rose-400",
  },
  warn: {
    box: "bg-amber-500/[0.07] dark:bg-amber-500/10",
    title: "text-amber-800 dark:text-amber-300",
    icon: "text-amber-500 dark:text-amber-400",
  },
  success: {
    box: "bg-emerald-500/[0.06] dark:bg-emerald-500/10",
    title: "text-emerald-700 dark:text-emerald-300",
    icon: "text-emerald-600 dark:text-emerald-400",
  },
} as const;

const COLLAPSE_AFTER = 4;

function ReportList({
  title,
  items,
  tone,
  icon: IconCmp,
  note,
}: {
  title: string;
  items: string[];
  tone: keyof typeof LIST_TONES;
  icon: Icon;
  note?: string;
}) {
  const [open, setOpen] = useState(false);
  if (!items.length) return null;
  const t = LIST_TONES[tone];
  const collapsible = items.length > COLLAPSE_AFTER;
  const shown = collapsible && !open ? items.slice(0, COLLAPSE_AFTER - 1) : items;
  return (
    <section className={cn("rounded-xl p-3", t.box)} aria-label={title}>
      <h3 className={cn("flex items-baseline gap-1.5 text-xs font-semibold", t.title)}>
        {title}
        <span className="font-normal tabular-nums opacity-70">{items.length}</span>
      </h3>
      <ul className="mt-2 space-y-1.5">
        {shown.map((item, i) => (
          <li key={`${i}-${item}`} className="flex gap-2 text-sm leading-relaxed text-body">
            <IconCmp aria-hidden className={cn("mt-[3px] h-3.5 w-3.5 shrink-0", t.icon)} />
            <span className="min-w-0">{item}</span>
          </li>
        ))}
      </ul>
      {collapsible ? (
        <Button
          variant="ghost"
          size="sm"
          className="-ml-2.5 mt-1"
          aria-expanded={open}
          icon={<ChevronDown className={cn("h-3.5 w-3.5 transition", open && "rotate-180")} />}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? "Show less" : `Show ${items.length - shown.length} more`}
        </Button>
      ) : null}
      {note ? <p className="mt-2 text-xs text-muted">{note}</p> : null}
    </section>
  );
}
