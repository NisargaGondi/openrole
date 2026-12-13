"use client";

import { Suspense, useCallback, useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AlertCircle, CheckCircle2, ClipboardPaste, Radar } from "lucide-react";
import { ActivityFeed } from "@/components/signal/ActivityFeed";
import { FilterChip } from "@/components/signal/FilterControls";
import { PageShell } from "@/components/signal/PageShell";
import { ScoutHistoryPanel } from "@/components/signal/ScoutHistoryPanel";
import { ScoutTargetsPanel } from "@/components/signal/ScoutTargetsPanel";
import { SplitGroup, SplitHandle, SplitPanel } from "@/components/signal/SplitLayout";
import { Button, Skeleton } from "@/components/signal/ui";
import { api } from "@/lib/api";
import { saveSession } from "@/lib/session";
import type { ActivityLine } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useVisibleInterval } from "@/lib/useVisibleInterval";

type ScoutMode = "automate" | "manual";
type ScoutResult = {
  ok: boolean;
  message: string;
  /** Quieter second line (what was skipped and why). */
  details?: string;
  saved?: number;
  signalJob?: string;
  errors?: string[];
};

const INPUT =
  "glass-input h-9 w-full rounded-lg px-3 text-sm text-heading outline-none placeholder:text-slate-400";

/** Report keys → plain words for the "Skipped …" line (same order as before). */
const SKIP_LABELS: [key: string, label: string][] = [
  ["skipped_already_seen", "already seen"],
  ["skipped_experience_mismatch", "wrong experience level"],
  ["skipped_stale", "too old"],
  ["skipped_start", "start date outside your window"],
  ["skipped_ghost", "likely ghost postings"],
  ["skipped_expired", "expired"],
  ["skipped_listing", "listing pages"],
  ["skipped_no_description", "no description"],
  ["skipped_role_mismatch", "different role"],
];

const PROFILE_SOURCE_LABELS: Record<string, string> = {
  scout_roles: "your role list",
  resume: "your resume",
  linkedin: "LinkedIn",
  github: "GitHub",
  website: "your website",
};

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function joinWords(items: string[]): string {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

export default function ScoutPage() {
  return (
    <Suspense fallback={<ScoutFallback />}>
      <ScoutPageInner />
    </Suspense>
  );
}

function ScoutFallback() {
  return (
    <div className="page-fit gap-2 p-1" aria-busy="true" aria-label="Loading Scout">
      <Skeleton className="h-14 w-full rounded-2xl" />
      <Skeleton className="min-h-0 flex-1 rounded-2xl" />
    </div>
  );
}

function Field({
  label,
  htmlFor,
  hint,
  aside,
  children,
}: {
  label: string;
  htmlFor?: string;
  hint?: ReactNode;
  aside?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="min-w-0 space-y-1.5">
      <div className="flex min-h-5 items-center justify-between gap-2">
        <label htmlFor={htmlFor} className="text-xs font-semibold text-heading">
          {label}
        </label>
        {aside}
      </div>
      {children}
      {hint ? <p className="text-[11px] leading-snug text-muted">{hint}</p> : null}
    </div>
  );
}

function FormSection({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  children: ReactNode;
}) {
  return (
    <section className="space-y-3 border-t glass-divider pt-5 first:border-t-0 first:pt-0">
      <div>
        <h3 className="text-sm font-semibold text-heading">{title}</h3>
        {description ? <p className="mt-0.5 text-xs text-muted">{description}</p> : null}
      </div>
      {children}
    </section>
  );
}

/** On/off switch. Pair with a <label htmlFor={id}> for its name. */
function Switch({
  id,
  checked,
  onChange,
  disabled,
  describedBy,
}: {
  id: string;
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  describedBy?: string;
}) {
  return (
    <button
      id={id}
      type="button"
      role="switch"
      aria-checked={checked}
      aria-describedby={describedBy}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className="inline-flex h-7 w-10 shrink-0 items-center justify-center rounded-full outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40 disabled:cursor-not-allowed"
    >
      <span
        className={cn(
          "relative h-5 w-9 rounded-full transition-colors",
          checked ? "bg-sky-600 dark:bg-sky-500" : "bg-slate-300 dark:bg-white/15",
        )}
      >
        <span
          className={cn(
            "absolute left-0.5 top-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-transform",
            checked && "translate-x-4",
          )}
        />
      </span>
    </button>
  );
}

function ToggleRow({
  id,
  label,
  hint,
  checked,
  onChange,
  disabled,
}: {
  id: string;
  label: string;
  hint?: string;
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <div className={cn("flex items-center justify-between gap-4 py-2", disabled && "opacity-50")}>
      <div className="min-w-0">
        <label
          htmlFor={id}
          className={cn("text-sm font-medium text-heading", disabled ? "cursor-not-allowed" : "cursor-pointer")}
        >
          {label}
        </label>
        {hint ? (
          <p id={`${id}-hint`} className="mt-0.5 text-xs text-muted">
            {hint}
          </p>
        ) : null}
      </div>
      <Switch
        id={id}
        checked={checked}
        onChange={onChange}
        disabled={disabled}
        describedBy={hint ? `${id}-hint` : undefined}
      />
    </div>
  );
}

function RangeField({
  id,
  label,
  value,
  min,
  max,
  onChange,
  disabled,
  valueText,
  hint,
  extra,
}: {
  id: string;
  label: string;
  value: number;
  min: number;
  max: number;
  onChange: (value: number) => void;
  disabled?: boolean;
  valueText: string;
  hint?: ReactNode;
  extra?: ReactNode;
}) {
  return (
    <Field
      label={label}
      htmlFor={id}
      hint={hint}
      aside={
        <span className="flex items-center gap-2">
          {extra}
          <span className="min-w-[2.5rem] text-right text-xs font-semibold tabular-nums text-heading">
            {valueText}
          </span>
        </span>
      }
    >
      <div className="flex items-center gap-2">
        <span className="w-6 text-right text-[11px] tabular-nums text-muted" aria-hidden>
          {min}
        </span>
        <input
          id={id}
          type="range"
          min={min}
          max={max}
          value={value}
          disabled={disabled}
          aria-valuetext={valueText}
          onChange={(e) => onChange(Number(e.target.value))}
          className="h-1.5 min-w-0 flex-1 cursor-pointer accent-sky-600 disabled:cursor-not-allowed disabled:opacity-40 dark:accent-sky-400"
        />
        <span className="w-6 text-[11px] tabular-nums text-muted" aria-hidden>
          {max}
        </span>
      </div>
    </Field>
  );
}

function ModeTabs({ mode, onChange }: { mode: ScoutMode; onChange: (mode: ScoutMode) => void }) {
  const tabs: { id: ScoutMode; label: string; icon: ReactNode }[] = [
    { id: "automate", label: "Find roles", icon: <Radar className="h-3.5 w-3.5" aria-hidden /> },
    { id: "manual", label: "Add one role", icon: <ClipboardPaste className="h-3.5 w-3.5" aria-hidden /> },
  ];
  return (
    <div role="tablist" aria-label="Scout mode" className="inline-flex rounded-lg bg-slate-500/10 p-0.5 dark:bg-white/[0.06]">
      {tabs.map((t) => {
        const active = mode === t.id;
        return (
          <button
            key={t.id}
            id={`scout-tab-${t.id}`}
            type="button"
            role="tab"
            aria-selected={active}
            aria-controls={`scout-panel-${t.id}`}
            onClick={() => onChange(t.id)}
            className={cn(
              "inline-flex h-7 items-center gap-1.5 rounded-md px-3 text-xs font-semibold outline-none transition-colors focus-visible:ring-2 focus-visible:ring-sky-500/40",
              active
                ? "bg-white text-heading shadow-sm dark:bg-white/[0.12]"
                : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200",
            )}
          >
            {t.icon}
            {t.label}
          </button>
        );
      })}
    </div>
  );
}

function ResultNotice({ result }: { result: ScoutResult }) {
  const Icon = result.ok ? CheckCircle2 : AlertCircle;
  return (
    <div
      role="status"
      className={cn(
        "flex items-start gap-2 rounded-xl px-3 py-2 text-xs",
        result.ok
          ? "bg-emerald-500/10 text-emerald-900 dark:text-emerald-100"
          : "bg-rose-500/10 text-rose-900 dark:text-rose-100",
      )}
    >
      <Icon
        className={cn(
          "mt-px h-3.5 w-3.5 shrink-0",
          result.ok ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400",
        )}
        aria-hidden
      />
      <div className="min-w-0 flex-1 space-y-1">
        <p className="font-medium">{result.message}</p>
        {result.details ? <p className="text-[11px] opacity-80">{result.details}</p> : null}
        {result.errors?.length ? (
          <ul className="list-inside list-disc space-y-0.5 text-[11px] opacity-80">
            {result.errors.map((message, index) => (
              <li key={index} className="break-words">
                {message}
              </li>
            ))}
          </ul>
        ) : null}
        {result.saved ? (
          <div className="flex flex-wrap gap-3 pt-0.5 text-[11px] font-semibold">
            <Link href="/jobs" className="underline underline-offset-2 hover:no-underline">
              Review in Jobs
            </Link>
            {result.signalJob ? (
              <Link
                href={`/?job=${encodeURIComponent(result.signalJob)}`}
                className="underline underline-offset-2 hover:no-underline"
              >
                Open top match in Signal
              </Link>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function ScoutPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [mode, setMode] = useState<ScoutMode>(() =>
    searchParams.get("mode") === "manual" ? "manual" : "automate",
  );

  // Follow ?mode=manual when the URL changes (state adjusted during render, not in an effect).
  const modeParam = searchParams.get("mode");
  const [seenModeParam, setSeenModeParam] = useState(modeParam);
  if (modeParam !== seenModeParam) {
    setSeenModeParam(modeParam);
    if (modeParam === "manual") setMode("manual");
  }

  const [terms, setTerms] = useState("");
  const [profileSources, setProfileSources] = useState<string[]>([]);
  const [contextLoaded, setContextLoaded] = useState(false);
  const [contextFailed, setContextFailed] = useState(false);
  const [location, setLocation] = useState("United States");
  const [resultsPerTerm, setResultsPerTerm] = useState(20);
  const [unlimitedIngest, setUnlimitedIngest] = useState(false);
  const [minScore, setMinScore] = useState(45);
  const [includeIndeed, setIncludeIndeed] = useState(true);
  const [includeLinkedin, setIncludeLinkedin] = useState(true);
  const [includeHandshake, setIncludeHandshake] = useState(true);
  const [includeTavily, setIncludeTavily] = useState(true);
  const [includeAts, setIncludeAts] = useState(true);
  const [includeCareerOps, setIncludeCareerOps] = useState(false);
  const [careerOpsCount, setCareerOpsCount] = useState<number | null>(null);
  const [importingCareerOps, setImportingCareerOps] = useState(false);
  const [requireOpt, setRequireOpt] = useState(false);
  const [maxAgeDays, setMaxAgeDays] = useState(30);
  const [runResumeAnalysis, setRunResumeAnalysis] = useState(false);
  const [dryRun, setDryRun] = useState(false);
  const [syncSheets, setSyncSheets] = useState(false);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<ScoutResult | null>(null);
  const [activity, setActivity] = useState<ActivityLine[]>([]);
  /** Bumped after a run or import so the side panels reload. */
  const [panelsKey, setPanelsKey] = useState(0);

  const [url, setUrl] = useState("");
  const [jobText, setJobText] = useState("");
  const [ingesting, setIngesting] = useState(false);
  const [ingestError, setIngestError] = useState<string | null>(null);

  const refreshActivity = useCallback(async () => {
    try {
      const { lines } = await api.activity();
      setActivity(lines);
    } catch {
      /* retry on next poll */
    }
  }, []);

  useEffect(() => {
    void api
      .scoutContext()
      .then((ctx) => {
        setTerms(ctx.search_terms.join(", "));
        setProfileSources(ctx.profile_sources || ["scout_roles"]);
        if (ctx.location_default) setLocation(ctx.location_default);
      })
      .catch(() => setContextFailed(true))
      .finally(() => setContextLoaded(true));
    void api
      .scoutCareerOpsPreview()
      .then((r) => {
        setCareerOpsCount(r.count);
      })
      .catch(() => setCareerOpsCount(null));
    queueMicrotask(() => void refreshActivity());
  }, [refreshActivity]);

  const scoutBusy = running || ingesting || importingCareerOps;
  useVisibleInterval(refreshActivity, scoutBusy ? 2000 : 8000);

  const sites = [...(includeIndeed ? ["indeed"] : []), ...(includeLinkedin ? ["linkedin"] : [])];
  const termCount = terms.split(",").map((t) => t.trim()).filter(Boolean).length;
  const sourceWords = profileSources.map((s) => PROFILE_SOURCE_LABELS[s] ?? s);
  const portalCount = careerOpsCount != null ? careerOpsCount.toLocaleString() : null;
  const termsHint = !contextLoaded
    ? null
    : contextFailed
      ? "Couldn’t load your saved roles. Type the roles to search, separated by commas."
      : [
          "Separate roles with commas.",
          termCount
            ? `${termCount} role${termCount === 1 ? "" : "s"}${sourceWords.length ? ` from ${joinWords(sourceWords)}` : ""}.`
            : null,
          "Edits here apply to this run only.",
        ]
          .filter(Boolean)
          .join(" ");

  const run = async () => {
    if (!sites.length && !includeCareerOps && !includeAts && !includeHandshake && !includeTavily) {
      setResult({ ok: false, message: "Turn on at least one source to run Scout." });
      return;
    }
    setRunning(true);
    setResult(null);
    void refreshActivity();
    try {
      const { report } = await api.scoutRun({
        search_terms: terms.split(",").map((t) => t.trim()).filter(Boolean),
        location,
        results_per_term: unlimitedIngest ? 0 : resultsPerTerm,
        min_score: minScore,
        sites,
        include_handshake: includeHandshake,
        include_tavily: includeTavily,
        include_ats_boards: includeAts,
        include_career_ops: includeCareerOps,
        require_opt_mention: requireOpt,
        max_age_days: maxAgeDays,
        run_resume_analysis: runResumeAnalysis,
        dry_run: dryRun,
        sync_sheets: syncSheets && !dryRun,
      });
      const skips = SKIP_LABELS.flatMap(([key, label]) => {
        const n = Number(report[key] ?? 0);
        return n ? [`${n.toLocaleString()} ${label}`] : [];
      });
      const ingested = Number(report.ingested_new ?? 0);
      const errors = Array.isArray(report.errors) ? report.errors.map(String) : [];
      const hits = Array.isArray(report.top_hits) ? report.top_hits : [];
      const bestSavedHit = hits.find((hit) => typeof hit.job_id === "string" && hit.job_id);
      const examined = Number(report.discovery_budget_used ?? report.discovered ?? 0);
      const found = Number(report.discovered ?? 0);
      const roles = `${ingested.toLocaleString()} new role${ingested === 1 ? "" : "s"}`;
      setResult({
        ok: !errors.length || ingested > 0,
        message:
          `Checked ${examined.toLocaleString()} new postings out of ${found.toLocaleString()} results. ` +
          (dryRun ? `Preview only: would save ${roles}.` : `Saved ${roles}.`),
        details: skips.length ? `Skipped ${joinWords(skips)}.` : undefined,
        saved: dryRun ? 0 : ingested,
        signalJob: !dryRun && ingested > 0 ? bestSavedHit?.job_id : undefined,
        errors,
      });
      await refreshActivity();
    } catch (e) {
      setResult({ ok: false, message: errorText(e) });
    } finally {
      setRunning(false);
      setPanelsKey((k) => k + 1);
    }
  };

  const importCareerOps = async () => {
    setImportingCareerOps(true);
    setResult(null);
    void refreshActivity();
    try {
      const res = await api.scoutCareerOpsImport({
        min_score: minScore,
        max_hits: null,
        dry_run: dryRun,
      });
      const skipped = [
        res.skipped_known ? `${res.skipped_known.toLocaleString()} already in Jobs` : null,
        res.skipped_no_description ? `${res.skipped_no_description.toLocaleString()} without a description` : null,
        res.skipped_listing ? `${res.skipped_listing.toLocaleString()} listing pages` : null,
      ].filter((s): s is string => Boolean(s));
      setResult({
        ok: true,
        saved: dryRun ? 0 : res.ingested_new,
        message: dryRun
          ? `Preview only: would import ${res.ingested_new.toLocaleString()} roles from the portal scanner.`
          : `Imported ${res.ingested_new.toLocaleString()} roles from the portal scanner.`,
        details: skipped.length ? `Skipped ${joinWords(skipped)}.` : undefined,
      });
      const preview = await api.scoutCareerOpsPreview().catch(() => null);
      if (preview) setCareerOpsCount(preview.count);
      await refreshActivity();
    } catch (e) {
      setResult({ ok: false, message: errorText(e) });
    } finally {
      setImportingCareerOps(false);
      setPanelsKey((k) => k + 1);
    }
  };

  const canIngest = Boolean(url.trim() || jobText.trim());

  const ingest = async () => {
    if (!canIngest || ingesting) return;
    setIngestError(null);
    setIngesting(true);
    void refreshActivity();
    try {
      const { job_id } = await api.ingest({
        job_url: url.trim() || undefined,
        job_text: jobText.trim() || undefined,
      });
      setUrl("");
      setJobText("");
      saveSession({ jobId: job_id, step: "qualify" });
      await refreshActivity();
      router.push(`/jobs?job=${encodeURIComponent(job_id)}&view=role`);
    } catch (err) {
      setIngestError(err instanceof Error ? err.message : "Couldn’t add this role.");
    } finally {
      setIngesting(false);
    }
  };

  const sources: { key: string; label: string; title: string; on: boolean; set: (v: boolean) => void }[] = [
    { key: "indeed", label: "Indeed", title: "Search Indeed", on: includeIndeed, set: setIncludeIndeed },
    { key: "linkedin", label: "LinkedIn", title: "Search LinkedIn", on: includeLinkedin, set: setIncludeLinkedin },
    {
      key: "handshake",
      label: "Handshake",
      title: "Search Handshake listings",
      on: includeHandshake,
      set: setIncludeHandshake,
    },
    {
      key: "tavily",
      label: "Web search",
      title: "Search the web for postings (Tavily)",
      on: includeTavily,
      set: setIncludeTavily,
    },
    {
      key: "ats",
      label: "Company job boards",
      title: "Check the job boards of your target companies",
      on: includeAts,
      set: setIncludeAts,
    },
  ];

  return (
    <PageShell
      title="Scout"
      subtitle="Find new roles, or add one posting yourself."
      main={
        <div className="glass flex h-full min-h-0 flex-1 flex-col overflow-hidden rounded-2xl">
          <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1.5 border-b glass-divider px-4 py-3">
            <ModeTabs mode={mode} onChange={setMode} />
            <p className="min-w-0 text-xs text-muted">
              {mode === "automate"
                ? "Searches job sites and company boards for roles that fit you."
                : "Add a single role from its link or description."}
            </p>
          </div>

          {mode === "automate" ? (
            <>
              <div
                id="scout-panel-automate"
                role="tabpanel"
                aria-labelledby="scout-tab-automate"
                className="min-h-0 flex-1 overflow-y-auto px-5 py-5"
              >
                <div className="mx-auto max-w-3xl space-y-5">
                  <FormSection title="What to look for">
                    <Field
                      label="Roles"
                      htmlFor="scout-terms"
                      hint={termsHint}
                    >
                      {contextLoaded ? (
                        <textarea
                          id="scout-terms"
                          value={terms}
                          rows={3}
                          onChange={(e) => setTerms(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") e.preventDefault();
                          }}
                          className="glass-input block w-full resize-y rounded-lg px-3 py-2 text-sm leading-relaxed text-heading outline-none placeholder:text-slate-400"
                          placeholder="Machine learning engineer, AI security engineer"
                        />
                      ) : (
                        <Skeleton className="h-[4.75rem] w-full rounded-lg" />
                      )}
                    </Field>
                    <div className="grid grid-cols-1 gap-4 sm:grid-cols-[minmax(0,1fr)_11rem]">
                      <Field label="Location" htmlFor="scout-location">
                        <input
                          id="scout-location"
                          value={location}
                          onChange={(e) => setLocation(e.target.value)}
                          className={INPUT}
                          placeholder="United States"
                        />
                      </Field>
                      <Field label="Posted within" htmlFor="scout-max-age">
                        <div className="flex items-center gap-2">
                          <input
                            id="scout-max-age"
                            type="number"
                            min={0}
                            max={365}
                            value={maxAgeDays}
                            onChange={(e) => setMaxAgeDays(Number(e.target.value) || 0)}
                            className="glass-input h-9 w-20 rounded-lg px-3 text-sm tabular-nums text-heading outline-none"
                          />
                          <span className="text-xs text-muted">days</span>
                        </div>
                      </Field>
                    </div>
                    <p className="text-[11px] leading-snug text-muted">
                      Use 0 days for any age. Roles without a date are kept. Internships and roles that start
                      outside your window are always skipped.
                    </p>
                  </FormSection>

                  <FormSection title="How many">
                    <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
                      <RangeField
                        id="scout-target"
                        label="New roles to save"
                        min={5}
                        max={50}
                        value={resultsPerTerm}
                        disabled={unlimitedIngest}
                        onChange={setResultsPerTerm}
                        valueText={unlimitedIngest ? "No limit" : String(resultsPerTerm)}
                        hint={
                          unlimitedIngest
                            ? "Saves every new match it finds. Roles already in Jobs are skipped."
                            : `Scout checks up to ${Math.max(30, Math.min(400, resultsPerTerm * 6))} new postings to find them.`
                        }
                        extra={
                          <span className="flex items-center">
                            <label htmlFor="scout-unlimited" className="cursor-pointer text-[11px] text-muted">
                              No limit
                            </label>
                            <Switch id="scout-unlimited" checked={unlimitedIngest} onChange={setUnlimitedIngest} />
                          </span>
                        }
                      />
                      <RangeField
                        id="scout-min-score"
                        label="Minimum match"
                        min={0}
                        max={100}
                        value={minScore}
                        onChange={setMinScore}
                        valueText={String(minScore)}
                        hint="Roles that score lower for you are skipped."
                      />
                    </div>
                  </FormSection>

                  <FormSection
                    title="Sources"
                    description="Where Scout looks. Company job boards are the companies listed on the right."
                  >
                    <div className="flex flex-wrap gap-1.5" role="group" aria-label="Sources">
                      {sources.map((s) => (
                        <FilterChip key={s.key} active={s.on} title={s.title} onClick={() => s.set(!s.on)}>
                          {s.label}
                        </FilterChip>
                      ))}
                      <FilterChip
                        active={includeCareerOps}
                        title="Include roles waiting in your portal scanner"
                        onClick={() => setIncludeCareerOps(!includeCareerOps)}
                      >
                        Portal scanner
                        {portalCount != null ? (
                          <span className="tabular-nums opacity-70">{portalCount}</span>
                        ) : null}
                      </FilterChip>
                    </div>
                    <p className="text-[11px] leading-snug text-muted">
                      Portal scanner roles are off by default. Turn them on for this run, or import them all
                      at once below.
                    </p>
                  </FormSection>

                  <FormSection title="Options">
                    <div className="-my-2 divide-y divide-slate-500/10 dark:divide-white/[0.06]">
                      <ToggleRow
                        id="scout-opt"
                        label="Only roles that mention OPT"
                        hint="Skip postings that don’t mention OPT."
                        checked={requireOpt}
                        onChange={setRequireOpt}
                      />
                      <ToggleRow
                        id="scout-resume"
                        label="Tailor my resume for strong matches"
                        hint="Prepares a resume for each role above your minimum match. Takes longer."
                        checked={runResumeAnalysis}
                        onChange={setRunResumeAnalysis}
                      />
                      <ToggleRow
                        id="scout-dry-run"
                        label="Preview only"
                        hint="Shows what Scout would add without saving anything."
                        checked={dryRun}
                        onChange={setDryRun}
                      />
                      <ToggleRow
                        id="scout-sheets"
                        label="Add saved roles to Google Sheets"
                        hint={dryRun ? "Not available while previewing." : undefined}
                        checked={syncSheets && !dryRun}
                        disabled={dryRun || running}
                        onChange={setSyncSheets}
                      />
                    </div>
                  </FormSection>
                </div>
              </div>

              <div className="shrink-0 space-y-2 border-t glass-divider px-4 py-3">
                {result ? (
                  <div className="max-h-44 overflow-y-auto">
                    <ResultNotice result={result} />
                  </div>
                ) : null}
                <div className="flex flex-wrap items-center justify-end gap-2">
                  <p className="mr-auto min-w-0 text-[11px] text-muted">
                    {running || importingCareerOps
                      ? "Progress shows in Live Activity."
                      : dryRun
                        ? "Preview only: nothing will be saved."
                        : null}
                  </p>
                  {careerOpsCount != null ? (
                    <Button
                      variant="secondary"
                      size="lg"
                      onClick={importCareerOps}
                      loading={importingCareerOps}
                      disabled={running || careerOpsCount === 0}
                      title="Add every role waiting in your portal scanner to Jobs"
                    >
                      {importingCareerOps ? "Importing…" : `Import portal roles (${portalCount})`}
                    </Button>
                  ) : null}
                  <Button
                    variant="primary"
                    size="lg"
                    onClick={run}
                    loading={running}
                    disabled={importingCareerOps}
                    icon={<Radar className="h-3.5 w-3.5" aria-hidden />}
                  >
                    {running ? "Scouting…" : "Run Scout"}
                  </Button>
                </div>
              </div>
            </>
          ) : (
            <div
              id="scout-panel-manual"
              role="tabpanel"
              aria-labelledby="scout-tab-manual"
              className="min-h-0 flex-1 overflow-y-auto px-5 py-5"
            >
              <div className="mx-auto max-w-xl space-y-4">
                <div>
                  <h3 className="text-sm font-semibold text-heading">Add one role</h3>
                  <p className="mt-0.5 text-xs text-muted">
                    Works with Greenhouse, Lever, Ashby, Handshake, Indeed and LinkedIn links. If the page
                    doesn’t load fully, paste the description too.
                  </p>
                </div>
                <Field label="Job link" htmlFor="scout-job-url">
                  <input
                    id="scout-job-url"
                    type="url"
                    inputMode="url"
                    placeholder="https://"
                    value={url}
                    onChange={(e) => setUrl(e.target.value)}
                    className={INPUT}
                  />
                </Field>
                <Field
                  label="Job description"
                  htmlFor="scout-job-text"
                  aside={<span className="text-[11px] text-muted">Optional</span>}
                >
                  <textarea
                    id="scout-job-text"
                    placeholder="Paste the full description"
                    value={jobText}
                    onChange={(e) => setJobText(e.target.value)}
                    rows={10}
                    className="glass-input block w-full resize-y rounded-lg px-3 py-2 text-sm leading-relaxed text-heading outline-none placeholder:text-slate-400"
                  />
                </Field>
                {ingestError ? (
                  <div
                    role="alert"
                    className="flex items-start gap-2 rounded-xl bg-rose-500/10 px-3 py-2 text-xs text-rose-900 dark:text-rose-100"
                  >
                    <AlertCircle className="mt-px h-3.5 w-3.5 shrink-0 text-rose-600 dark:text-rose-400" aria-hidden />
                    <span className="min-w-0 break-words">{ingestError}</span>
                  </div>
                ) : null}
                <Button
                  variant="primary"
                  size="lg"
                  className="w-full"
                  onClick={ingest}
                  loading={ingesting}
                  disabled={!canIngest}
                >
                  {ingesting ? "Adding…" : "Add and open in Jobs"}
                </Button>
              </div>
            </div>
          )}
        </div>
      }
      sidebar={
        <SplitGroup id="scout-sidebar-v2" orientation="vertical" className="min-h-0 flex-1">
          <SplitPanel id="scout-activity" defaultSize={34} minSize={20}>
            <ActivityFeed
              lines={activity}
              busy={running || ingesting}
              busyLabel={ingesting ? "Adding the role…" : "Scout is running…"}
              fillHeight
              resizeKey="scout-live-activity"
            />
          </SplitPanel>
          <SplitHandle />
          <SplitPanel id="scout-targets" defaultSize={38} minSize={22}>
            <ScoutTargetsPanel refreshKey={panelsKey} />
          </SplitPanel>
          <SplitHandle />
          <SplitPanel id="scout-history" defaultSize={28} minSize={16}>
            <ScoutHistoryPanel refreshKey={panelsKey} />
          </SplitPanel>
        </SplitGroup>
      }
    />
  );
}
