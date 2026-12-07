"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ActivityFeed } from "@/components/signal/ActivityFeed";
import { PageShell } from "@/components/signal/PageShell";
import { ScoutHistoryPanel } from "@/components/signal/ScoutHistoryPanel";
import { ScoutTargetsPanel } from "@/components/signal/ScoutTargetsPanel";
import { api } from "@/lib/api";
import { saveSession } from "@/lib/session";
import type { ActivityLine } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useVisibleInterval } from "@/lib/useVisibleInterval";
import { SplitGroup, SplitHandle, SplitPanel } from "@/components/signal/SplitLayout";
import { SectionKicker } from "@/components/signal/ui";

type ScoutMode = "automate" | "manual";
type ScoutResult = {
  ok: boolean;
  message: string;
  saved?: number;
  signalJob?: string;
  errors?: string[];
};

export default function ScoutPage() {
  return (
    <Suspense fallback={<p className="py-20 text-center text-slate-500">Loading Scout…</p>}>
      <ScoutPageInner />
    </Suspense>
  );
}

function ScoutPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [mode, setMode] = useState<ScoutMode>(() =>
    searchParams.get("mode") === "manual" ? "manual" : "automate",
  );

  useEffect(() => {
    if (searchParams.get("mode") === "manual") setMode("manual");
  }, [searchParams]);

  const [terms, setTerms] = useState("");
  const [focusSummary, setFocusSummary] = useState("");
  const [profileSources, setProfileSources] = useState<string[]>([]);
  const [contextLoaded, setContextLoaded] = useState(false);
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
        setFocusSummary(ctx.focus_summary || "");
        setProfileSources(ctx.profile_sources || ["scout_roles"]);
        if (ctx.location_default) setLocation(ctx.location_default);
      })
      .catch(() => setFocusSummary(""))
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

  const run = async () => {
    if (!sites.length && !includeCareerOps && !includeAts && !includeHandshake && !includeTavily) {
      setResult({
        ok: false,
        message: "Enable at least one source (career-ops, ATS, Tavily, Handshake, Indeed, or LinkedIn).",
      });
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
      const skips = [
        report.skipped_already_seen ? `already seen ${String(report.skipped_already_seen)}` : null,
        report.skipped_experience_mismatch ? `experience ${String(report.skipped_experience_mismatch)}` : null,
        report.skipped_stale ? `stale ${String(report.skipped_stale)}` : null,
        report.skipped_start ? `start ${String(report.skipped_start)}` : null,
        report.skipped_ghost ? `ghost ${String(report.skipped_ghost)}` : null,
        report.skipped_expired ? `expired ${String(report.skipped_expired)}` : null,
        report.skipped_listing ? `listing ${String(report.skipped_listing)}` : null,
        report.skipped_no_description ? `no JD ${String(report.skipped_no_description)}` : null,
        report.skipped_role_mismatch ? `role ${String(report.skipped_role_mismatch)}` : null,
      ].filter(Boolean);
      const ingested = Number(report.ingested_new ?? 0);
      const errors = Array.isArray(report.errors) ? report.errors.map(String) : [];
      const hits = Array.isArray(report.top_hits) ? report.top_hits : [];
      const bestSavedHit = hits.find((hit) => typeof hit.job_id === "string" && hit.job_id);
      const examined = Number(report.discovery_budget_used ?? report.discovered ?? 0);
      const found = Number(report.discovered ?? 0);
      setResult({
        ok: !errors.length || ingested > 0,
        message: `Inspected ${examined} new postings from ${found} results. ${dryRun ? "Would save" : "Saved"} ${ingested} new role${ingested === 1 ? "" : "s"}.` +
          (skips.length ? ` Skipped ${skips.join(" · ")}.` : ""),
        saved: dryRun ? 0 : ingested,
        signalJob: !dryRun && ingested > 0 ? bestSavedHit?.job_id : undefined,
        errors,
      });
      await refreshActivity();
    } catch (e) {
      setResult({ ok: false, message: String(e) });
    } finally {
      setRunning(false);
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
      setResult({
        ok: true,
        saved: dryRun ? 0 : res.ingested_new,
        message: dryRun
          ? `Dry run · would import ${res.ingested_new} career-ops roles (${res.skipped_known} already known)`
          : `Imported ${res.ingested_new} career-ops roles · ${res.skipped_known} known · ${res.skipped_no_description ?? 0} no JD · ${res.skipped_listing ?? 0} listing`,
      });
      const preview = await api.scoutCareerOpsPreview().catch(() => null);
      if (preview) setCareerOpsCount(preview.count);
      await refreshActivity();
    } catch (e) {
      setResult({ ok: false, message: String(e) });
    } finally {
      setImportingCareerOps(false);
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
      setIngestError(err instanceof Error ? err.message : "Ingest failed");
    } finally {
      setIngesting(false);
    }
  };

  return (
    <PageShell
      title="Scout"
      subtitle="Find roles or paste a posting."
      main={
        <div className="glass flex h-full min-h-0 flex-1 flex-col overflow-hidden rounded-2xl">
          <div className="shrink-0 border-b glass-divider p-4">
            <div className="inline-flex rounded-full bg-slate-100/80 p-1 dark:bg-slate-800/80">
              <button
                type="button"
                onClick={() => setMode("automate")}
                className={cn(
                  "rounded-full px-4 py-1.5 text-xs font-bold transition",
                  mode === "automate"
                    ? "bg-white text-indigo-700 shadow-sm dark:bg-slate-700 dark:text-indigo-200"
                    : "text-slate-500 hover:text-slate-700 dark:hover:text-slate-300",
                )}
              >
                Automate scout
              </button>
              <button
                type="button"
                onClick={() => setMode("manual")}
                className={cn(
                  "rounded-full px-4 py-1.5 text-xs font-bold transition",
                  mode === "manual"
                    ? "bg-white text-indigo-700 shadow-sm dark:bg-slate-700 dark:text-indigo-200"
                    : "text-slate-500 hover:text-slate-700 dark:hover:text-slate-300",
                )}
              >
                Manual ingest
              </button>
            </div>
            <p className="mt-2 text-[11px] text-slate-500">
              {mode === "automate"
                ? "Search from config/scout_roles.yml. Quality gates drop listing pages and empty JDs."
                : "Paste a URL or JD to ingest one role."}
            </p>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto p-5">
            {mode === "automate" ? (
              <div className="space-y-5">
                <div className="space-y-3">
                  <label className="block text-sm font-semibold">Search terms</label>
                  {!contextLoaded ? (
                    <p className="text-xs text-muted">Loading role set from config/scout_roles.yml…</p>
                  ) : null}
                  {focusSummary && contextLoaded ? <p className="text-xs text-muted">{focusSummary}</p> : null}
                  {profileSources.length > 0 && contextLoaded ? (
                    <p className="text-xs text-muted">Signal from: {profileSources.join(", ")}</p>
                  ) : null}
                  <input
                    value={terms}
                    onChange={(e) => setTerms(e.target.value)}
                    className="glass-input w-full rounded-xl px-3 py-2"
                    placeholder="machine learning engineer, AI security engineer, …"
                  />
                  <p className="text-[11px] text-slate-500">
                    Edit <code className="text-[10px]">config/scout_roles.yml</code> for the default role set
                    (search terms + title allow/deny). Comma-separate terms here for this run.
                  </p>

                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                    <div>
                      <label className="block text-sm font-semibold">Location</label>
                      <input
                        value={location}
                        onChange={(e) => setLocation(e.target.value)}
                        className="glass-input w-full rounded-xl px-3 py-2"
                      />
                    </div>
                    <div>
                      <label className="flex items-center justify-between gap-2 text-sm font-semibold">
                        <span>
                          Target new roles{" "}
                          {unlimitedIngest ? "(no limit)" : `(${resultsPerTerm})`}
                        </span>
                        <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-indigo-700 dark:text-indigo-300">
                          <input
                            type="checkbox"
                            checked={unlimitedIngest}
                            onChange={(e) => setUnlimitedIngest(e.target.checked)}
                          />
                          No limit
                        </span>
                      </label>
                      <input
                        type="range"
                        min={5}
                        max={50}
                        value={resultsPerTerm}
                        disabled={unlimitedIngest}
                        onChange={(e) => setResultsPerTerm(Number(e.target.value))}
                        className="mt-1 w-full disabled:opacity-40"
                      />
                      <p className="mt-1 text-[11px] text-slate-500">
                        {unlimitedIngest
                          ? "Keeps adding every new non-duplicate hit (soft-capped for API safety). URLs already in Jobs are skipped."
                          : `Scout can inspect up to ${Math.max(30, Math.min(400, resultsPerTerm * 6))} new postings to find matches.`}
                      </p>
                    </div>
                    <div>
                      <label className="block text-sm font-semibold">Min match score ({minScore})</label>
                      <input
                        type="range"
                        min={0}
                        max={100}
                        value={minScore}
                        onChange={(e) => setMinScore(Number(e.target.value))}
                        className="w-full"
                      />
                    </div>
                  </div>
                </div>

                <div className="space-y-3">
                  <SectionKicker>Sources</SectionKicker>
                  <div className="flex flex-wrap gap-3 text-sm">
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={includeIndeed}
                        onChange={(e) => setIncludeIndeed(e.target.checked)}
                      />{" "}
                      Indeed
                    </label>
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={includeLinkedin}
                        onChange={(e) => setIncludeLinkedin(e.target.checked)}
                      />{" "}
                      LinkedIn
                    </label>
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={includeHandshake}
                        onChange={(e) => setIncludeHandshake(e.target.checked)}
                      />{" "}
                      Handshake
                    </label>
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={includeTavily}
                        onChange={(e) => setIncludeTavily(e.target.checked)}
                      />{" "}
                      Tavily web
                    </label>
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={includeAts}
                        onChange={(e) => setIncludeAts(e.target.checked)}
                      />{" "}
                      ATS boards
                    </label>
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={includeCareerOps}
                        onChange={(e) => setIncludeCareerOps(e.target.checked)}
                      />{" "}
                      career-ops portals
                      {careerOpsCount != null ? (
                        <span className="font-normal text-slate-500">({careerOpsCount} pending)</span>
                      ) : null}
                    </label>
                  </div>
                  <p className="text-xs text-slate-500">
                    Off by default. First refresh career-ops with{" "}
                    <code className="text-[10px]">cd career-ops && npm run scan</code> (align{" "}
                    <code className="text-[10px]">portals.yml</code> title_filter with your role set), then
                    enable merge here or use Import all career-ops. Import fetches job descriptions and
                    drops listing pages / empty JDs.
                  </p>
                </div>

                <div className="space-y-3">
                  <SectionKicker>Filters</SectionKicker>
                  <div className="flex flex-wrap items-center gap-4 text-sm">
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={requireOpt}
                        onChange={(e) => setRequireOpt(e.target.checked)}
                      />{" "}
                      Require OPT mention
                    </label>
                    <label className="flex items-center gap-2">
                      Max age
                      <input
                        type="number"
                        min={0}
                        max={365}
                        value={maxAgeDays}
                        onChange={(e) => setMaxAgeDays(Number(e.target.value) || 0)}
                        className="glass-input w-16 rounded-xl px-2 py-1 text-xs font-semibold"
                      />
                      days
                    </label>
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={runResumeAnalysis}
                        onChange={(e) => setRunResumeAnalysis(e.target.checked)}
                      />{" "}
                      Resume analysis
                    </label>
                    <label className="flex items-center gap-2">
                      <input type="checkbox" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} />{" "}
                      Dry run
                    </label>
                  </div>
                  <p className="text-xs text-slate-500">
                    Unknown posted dates stay in. 0 disables the age gate. Join window is Dec 2026–Jun 2027.
                    Intern-only and class-of-2025-only roles are dropped before LLM.
                  </p>
                </div>

                <div className="space-y-3">
                  <SectionKicker>Run</SectionKicker>
                  <label className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={syncSheets && !dryRun}
                      disabled={dryRun || running}
                      onChange={(e) => setSyncSheets(e.target.checked)}
                    />
                    Sync saved roles to Google Sheets
                  </label>
                  <div className="flex flex-col gap-2 sm:flex-row">
                    <button
                      type="button"
                      onClick={run}
                      disabled={running || importingCareerOps}
                      className="btn-primary flex-1 disabled:opacity-60"
                    >
                      {running ? "Scouting… (watch Live Activity →)" : "Run Scout"}
                    </button>
                    <button
                      type="button"
                      onClick={importCareerOps}
                      disabled={running || importingCareerOps || careerOpsCount === 0}
                      className="rounded-full border border-indigo-200 bg-white px-4 py-2.5 text-sm font-bold text-indigo-700 transition hover:bg-indigo-50 disabled:opacity-60 dark:border-indigo-500/30 dark:bg-slate-900 dark:text-indigo-300 dark:hover:bg-indigo-950/40"
                      title="Push every career-ops pending/scan URL into OpenRole Jobs"
                    >
                      {importingCareerOps
                        ? "Importing career-ops…"
                        : `Import all career-ops${careerOpsCount != null ? ` (${careerOpsCount})` : ""}`}
                    </button>
                  </div>
                  {result ? (
                    <div
                      className={cn(
                        "glass rounded-xl px-3 py-2 text-sm",
                        result.ok
                          ? "text-emerald-800 dark:text-emerald-200"
                          : "text-rose-800 dark:text-rose-200",
                      )}
                    >
                      {result.message}
                      {result.errors?.length ? (
                        <ul className="mt-1 list-inside list-disc text-xs">
                          {result.errors.map((message, index) => <li key={index}>{message}</li>)}
                        </ul>
                      ) : null}
                      {result.saved ? (
                        <div className="mt-1 flex flex-wrap gap-3 font-semibold underline-offset-2">
                          <a href="/jobs" className="underline">Review in Jobs</a>
                          {result.signalJob ? (
                            <a href={`/?job=${encodeURIComponent(result.signalJob)}`} className="underline">Open top match in Signal</a>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              </div>
            ) : (
              <div className="mx-auto max-w-xl space-y-4">
                <div>
                  <h3 className="text-sm font-bold text-slate-800 dark:text-white">Ingest one role</h3>
                  <p className="mt-1 text-xs text-slate-500">
                    Greenhouse, Lever, Ashby, Handshake, Indeed, LinkedIn, or paste the JD text when the
                    scrape is thin.
                  </p>
                </div>
                <input
                  placeholder="Job URL (Greenhouse, Lever, Handshake, Indeed…)"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  className="glass-input w-full rounded-xl px-3 py-2 text-sm"
                />
                <div>
                  <label
                    htmlFor="scout-job-text"
                    className="mb-1 block text-xs font-semibold uppercase tracking-wide text-muted"
                  >
                    Paste description <span className="font-normal normal-case">(optional)</span>
                  </label>
                  <textarea
                    id="scout-job-text"
                    placeholder="Full job description (when URL scrape is thin)"
                    value={jobText}
                    onChange={(e) => setJobText(e.target.value)}
                    rows={10}
                    className="glass-input w-full resize-y rounded-xl px-3 py-2 text-sm leading-relaxed"
                  />
                </div>
                {ingestError ? (
                  <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950/40 dark:text-red-300">
                    {ingestError}
                  </p>
                ) : null}
                <button
                  type="button"
                  onClick={ingest}
                  disabled={!canIngest || ingesting}
                  className="btn-primary w-full disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {ingesting ? "Ingesting…" : "Ingest & open in Jobs"}
                </button>
              </div>
            )}
          </div>
        </div>
      }
      sidebar={
        <SplitGroup id="scout-sidebar-v2" orientation="vertical" className="min-h-0 flex-1">
          <SplitPanel id="scout-activity" defaultSize={34} minSize={20}>
            <ActivityFeed
              lines={activity}
              busy={running || ingesting}
              busyLabel={ingesting ? "Ingesting…" : "Scout running…"}
              fillHeight
              resizeKey="scout-live-activity"
            />
          </SplitPanel>
          <SplitHandle />
          <SplitPanel id="scout-targets" defaultSize={38} minSize={22}>
            <ScoutTargetsPanel />
          </SplitPanel>
          <SplitHandle />
          <SplitPanel id="scout-history" defaultSize={28} minSize={16}>
            <ScoutHistoryPanel />
          </SplitPanel>
        </SplitGroup>
      }
    />
  );
}
