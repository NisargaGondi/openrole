"use client";

import { useEffect, useState } from "react";
import {
  Cloud,
  Database,
  Flame,
  Globe,
  Loader2,
  Radar,
  Search,
  Sparkles,
  Users,
} from "lucide-react";
import { api } from "@/lib/api";
import { PageHeader, SectionCard } from "@/components/signal/ui";
import {
  loadLiveUpdatePrefs,
  saveLiveUpdatePrefs,
  type LiveUpdatePrefs,
} from "@/lib/uiPrefs";
import type { SettingsResponse } from "@/lib/types";
import { cn } from "@/lib/utils";

const ICONS: Record<string, typeof Cloud> = {
  vertex: Cloud,
  fireworks: Flame,
  jobspy: Search,
  handshake: Users,
  careershift: Globe,
  apollo: Users,
  tavily: Radar,
  notion: Database,
};

const CONNECTION_WHY: Record<string, string> = {
  vertex: "Optional Google Vertex models.",
  fireworks: "Runs qualify, drafts, and research.",
  jobspy: "Indeed / LinkedIn discovery in Scout.",
  handshake: "Campus job listings and people search.",
  careershift: "Alumni / people search for outreach.",
  apollo: "Optional contact enrichment.",
  tavily: "Web research for companies and people.",
  notion: "Optional export / notes bridge.",
  "career-ops": "Bridge to career-ops CV pipeline.",
};

function formatServiceLabel(key: string): string {
  if (key.startsWith("llm/")) return key.slice(4);
  return key;
}

const ROLE_PLAIN: Record<string, { title: string; why: string }> = {
  ingestion: {
    title: "Parsing postings",
    why: "Reads JDs and extracts requirements quickly.",
  },
  research: {
    title: "Research",
    why: "Company / people briefs before you write.",
  },
  writing: {
    title: "Drafts (outreach & apply)",
    why: "Emails, LinkedIn, and application answers — uses Kimi on your setup.",
  },
  fast: {
    title: "Fast helpers",
    why: "Short navigation and extraction (form drive).",
  },
  default: {
    title: "Default / evaluate",
    why: "Qualify scores and general reasoning.",
  },
};

type TabId = "prefs" | "models" | "connections" | "usage" | "advanced";

const TABS: { id: TabId; label: string; hint: string }[] = [
  { id: "prefs", label: "Preferences", hint: "Daily toggles" },
  { id: "models", label: "AI models", hint: "What each model does" },
  { id: "connections", label: "Connections", hint: "Integrations status" },
  { id: "usage", label: "Usage", hint: "Estimated cost" },
  { id: "advanced", label: "Advanced", hint: "Daemons & tests" },
];

function DaemonRow({
  label,
  mode,
  running,
  pid,
  extra,
  startCmd,
  stopCmd,
}: {
  label: string;
  mode: string;
  running: boolean;
  pid?: number | null;
  extra?: string;
  startCmd: string;
  stopCmd: string;
}) {
  return (
    <div className="mb-5 last:mb-0">
      <p className="mb-2 text-xs font-semibold text-slate-700 dark:text-slate-200">
        {label} · mode <span className="font-mono">{mode}</span>
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <span
          className={`rounded-full px-3 py-1 text-xs font-bold ${
            running
              ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300"
              : "bg-slate-100 text-slate-500 dark:bg-slate-800"
          }`}
        >
          {running ? "Running" : "Not running"}
        </span>
        {running && (
          <span className="text-xs text-slate-500">
            pid {pid ?? "?"}
            {extra ? ` · ${extra}` : ""}
          </span>
        )}
      </div>
      <p className="mt-2 text-xs text-slate-500">
        Manual: <code className="rounded bg-slate-100 px-1 dark:bg-slate-800">{startCmd}</code>
        {" · "}
        <code className="rounded bg-slate-100 px-1 dark:bg-slate-800">{stopCmd}</code>
      </p>
    </div>
  );
}

export default function SettingsPage() {
  const [data, setData] = useState<SettingsResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [tab, setTab] = useState<TabId>("prefs");

  useEffect(() => {
    api
      .settings()
      .then((d) => {
        setData(d);
        setLoadError(null);
      })
      .catch((e) => setLoadError(String(e)));
  }, []);

  if (loadError) {
    return (
      <div className="py-16 text-center">
        <p className="text-sm font-semibold text-red-600">Could not load settings</p>
        <p className="mt-1 text-xs text-slate-500">{loadError}</p>
        <p className="mt-2 text-xs text-slate-500">Start the API, then refresh.</p>
      </div>
    );
  }

  if (!data) {
    return <p className="py-20 text-center text-slate-500">Loading settings…</p>;
  }

  return (
    <div className="mx-auto max-w-3xl space-y-8">
      <PageHeader
        title="Settings"
        subtitle="Student-friendly prefs first. Models and ops live in their own tabs."
      />

      <div className="flex flex-wrap gap-2">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => setTab(t.id)}
            className={cn(
              "rounded-full px-3.5 py-1.5 text-xs font-semibold transition",
              tab === t.id
                ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900"
                : "bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300",
            )}
            title={t.hint}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === "prefs" && (
        <div className="space-y-6">
          <LiveUpdatesCard />
          <p className="text-xs text-muted">
            Provider: <span className="font-semibold text-heading">{data.llm_provider}</span>
            {" · "}
            env: <span className="font-semibold text-heading">{data.app_env}</span>
          </p>
        </div>
      )}

      {tab === "models" && (
        <SectionCard
          title="AI models"
          description="Read-only from .env. Restart the API after you change providers. Drafts use the Writing model."
          tight
        >
          <dl className="space-y-3">
            {(["writing", "research", "ingestion", "fast", "default"] as const).map((role) => {
              const plain = ROLE_PLAIN[role];
              return (
                <div
                  key={role}
                  className="rounded-2xl bg-sky-50/70 px-4 py-3 ring-1 ring-sky-100 dark:bg-sky-950/30 dark:ring-sky-800/40"
                >
                  <dt className="text-sm font-semibold text-heading">{plain.title}</dt>
                  <dd className="mt-0.5 text-xs text-muted">{plain.why}</dd>
                  <dd className="mt-2 font-mono text-sm font-semibold text-sky-800 dark:text-sky-200">
                    {data.llm_models[role]}
                  </dd>
                </div>
              );
            })}
          </dl>
        </SectionCard>
      )}

      {tab === "connections" && (
        <div>
          <p className="mb-4 text-sm text-muted">
            Green means keys or bridges are configured. Nothing here sends applications for you.
          </p>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            {data.integrations.map((item) => {
              const Icon = ICONS[item.key] ?? Sparkles;
              const why = CONNECTION_WHY[item.key] ?? "Optional integration.";
              return (
                <div
                  key={item.key}
                  className={cn(
                    "glass rounded-2xl p-4 ring-1",
                    item.ok
                      ? "ring-emerald-200 dark:ring-emerald-800"
                      : "ring-black/[0.04] dark:ring-white/10",
                  )}
                >
                  <Icon className={cn("mb-2 h-6 w-6", item.ok ? "text-sky-600" : "text-slate-300")} />
                  <p className="text-sm font-semibold text-heading">{item.name}</p>
                  <p className={cn("text-xs font-semibold", item.ok ? "text-emerald-600" : "text-slate-400")}>
                    {item.ok ? "Connected" : "Not configured"}
                  </p>
                  <p className="mt-2 text-xs text-muted">{why}</p>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {tab === "usage" && (
        <SectionCard
          title="API usage & estimated cost"
          description={`${data.usage.event_count ?? 0} events · rough estimates only.`}
          tight
        >
          <div className="mb-5 flex items-baseline gap-2">
            <span className="text-3xl font-extrabold text-sky-700 dark:text-sky-300">
              ${data.usage.total_est_cost_usd.toFixed(2)}
            </span>
            <span className="text-sm text-slate-500">total tracked</span>
          </div>
          <table className="mb-8 w-full text-sm">
            <thead>
              <tr className="border-b border-sky-100 text-left text-xs uppercase text-slate-500 dark:border-sky-800/40">
                <th className="pb-2">Service</th>
                <th className="pb-2">Calls</th>
                <th className="pb-2">Rate</th>
                <th className="pb-2">Cost</th>
              </tr>
            </thead>
            <tbody>
              {data.usage.services.map((s) => (
                <tr key={s.key} className="border-b border-sky-50 dark:border-sky-900/30">
                  <td className="py-2.5 font-medium">{formatServiceLabel(s.key)}</td>
                  <td className="py-2.5">{s.calls}</td>
                  <td className="py-2.5 text-slate-500">${s.rate_usd.toFixed(3)}/call</td>
                  <td className="py-2.5 font-semibold">${s.est_cost_usd.toFixed(3)}</td>
                </tr>
              ))}
            </tbody>
          </table>

          {(data.usage.by_job?.length ?? 0) > 0 && (
            <>
              <h3 className="mb-3 text-xs font-semibold text-muted">Cost by job</h3>
              <div className="mb-8 space-y-3">
                {data.usage.by_job!.map((j) => (
                  <div
                    key={j.job_id}
                    className="rounded-2xl bg-sky-50/60 px-4 py-3 dark:bg-sky-950/30"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-sm font-semibold text-heading">
                        {j.job_title ?? j.company ?? j.job_id.slice(0, 8)}
                      </p>
                      <p className="text-xs font-bold text-sky-700 dark:text-sky-300">
                        ${j.total_cost_usd.toFixed(3)} · {j.total_calls} calls
                      </p>
                    </div>
                    <p className="mt-1 text-[10px] text-slate-500">
                      {Object.entries(j.steps)
                        .map(([k, v]) => `${k}: $${v.toFixed(3)}`)
                        .join(" · ")}
                    </p>
                  </div>
                ))}
              </div>
            </>
          )}

          {(data.usage.recent?.length ?? 0) > 0 && (
            <>
              <h3 className="mb-3 text-xs font-semibold text-muted">Recent events</h3>
              <ul className="max-h-56 space-y-2 overflow-y-auto text-xs text-slate-600">
                {data.usage.recent!.slice(0, 15).map((e, i) => (
                  <li
                    key={i}
                    className="rounded-lg border border-sky-50 px-3 py-2 dark:border-sky-900/30"
                  >
                    <span className="font-semibold text-sky-700 dark:text-sky-300">
                      {formatServiceLabel(e.service)}
                    </span>
                    {e.company && ` · ${e.company}`}
                    {e.pipeline_step && ` · ${e.pipeline_step}`}
                    {` · $${e.est_cost_usd.toFixed(4)}`}
                  </li>
                ))}
              </ul>
            </>
          )}
        </SectionCard>
      )}

      {tab === "advanced" && (
        <div className="space-y-6">
          {(data.careershift_daemon || data.handshake_daemon) && (
            <SectionCard
              title="Browser daemons"
              description={
                data.browser_daemon_on_demand
                  ? "On-demand: scout and pipeline start/stop Handshake and CareerShift as needed."
                  : "Manual: start daemons before scout or people search."
              }
              tight
            >
              {data.careershift_daemon && (
                <DaemonRow
                  label="CareerShift"
                  mode={data.careershift_daemon.mode}
                  running={data.careershift_daemon.running}
                  pid={data.careershift_daemon.pid}
                  extra={
                    data.careershift_daemon.running
                      ? [
                          data.careershift_daemon.searches != null &&
                            `${data.careershift_daemon.searches} searches`,
                          data.careershift_daemon.idle_s != null &&
                            `idle ${Math.round(data.careershift_daemon.idle_s)}s`,
                        ]
                          .filter(Boolean)
                          .join(" · ")
                      : undefined
                  }
                  startCmd="bash scripts/run_careershift_daemon.sh"
                  stopCmd="bash scripts/careershift_daemon_ctl.sh stop"
                />
              )}
              {data.handshake_daemon && (
                <DaemonRow
                  label="Handshake"
                  mode={data.handshake_daemon.mode}
                  running={data.handshake_daemon.running}
                  pid={data.handshake_daemon.pid}
                  extra={
                    data.handshake_daemon.running
                      ? [
                          data.handshake_daemon.calls != null && `${data.handshake_daemon.calls} calls`,
                          data.handshake_daemon.idle_s != null &&
                            `idle ${Math.round(data.handshake_daemon.idle_s)}s`,
                        ]
                          .filter(Boolean)
                          .join(" · ")
                      : undefined
                  }
                  startCmd="bash scripts/run_handshake_daemon.sh"
                  stopCmd="bash scripts/handshake_daemon_ctl.sh stop"
                />
              )}
            </SectionCard>
          )}

          <SectionCard title="API tests" description="Quick probes. Results also appear in Live Activity." tight>
            <div className="flex flex-wrap gap-2">
              {[
                { id: "jobspy_indeed", label: "Test Indeed (JobSpy)" },
                { id: "jobspy_linkedin", label: "Test LinkedIn (JobSpy)" },
                { id: "apollo", label: "Test Apollo" },
                { id: "careershift", label: "Test CareerShift" },
              ].map(({ id, label }) => (
                <TestButton key={id} service={id} label={label} />
              ))}
            </div>
          </SectionCard>

          <SectionCard
            title="Browser login"
            description="Opens local Chrome. Cookies stay in ~/.openrole and ~/.handshake-mcp."
            tight
          >
            <div className="flex flex-wrap gap-2">
              <LoginButton provider="handshake" label="Handshake login" />
              <LoginButton provider="careershift" label="CareerShift login" />
              <LoginButton provider="handshake" label="Handshake (clear profile)" clear />
              <LoginButton provider="careershift" label="CareerShift (clear profile)" clear />
            </div>
          </SectionCard>

          <p className="text-sm text-slate-500">
            Configure keys in <code className="rounded bg-slate-100 px-1 dark:bg-slate-800">.env</code> at
            the repo root. Restart the API after changes.
          </p>
        </div>
      )}
    </div>
  );
}

function LiveUpdatesCard() {
  const [prefs, setPrefs] = useState<LiveUpdatePrefs>(() => loadLiveUpdatePrefs());

  const update = (patch: Partial<LiveUpdatePrefs>) => {
    const next = { ...prefs, ...patch };
    setPrefs(next);
    saveLiveUpdatePrefs(next);
  };

  return (
    <SectionCard
      title="Live updates & banners"
      description="What refreshes while you work. Turn off if the UI feels chatty."
      tight
    >
      <div className="space-y-4 text-sm text-slate-700 dark:text-slate-200">
        <label className="flex items-start gap-3">
          <input
            type="checkbox"
            className="mt-1"
            checked={prefs.pollActivity}
            onChange={(e) => update({ pollActivity: e.target.checked })}
          />
          <span>
            <span className="font-semibold">Poll activity feed</span>
            <span className="mt-0.5 block text-xs text-slate-500">
              Refresh Jobs / Signal / bell about every 8–10s while this tab is visible.
            </span>
          </span>
        </label>
        <label className="flex items-start gap-3">
          <input
            type="checkbox"
            className="mt-1"
            checked={prefs.showPipelineBanner}
            onChange={(e) => update({ showPipelineBanner: e.target.checked })}
          />
          <span>
            <span className="font-semibold">Show pipeline status chip</span>
            <span className="mt-0.5 block text-xs text-slate-500">
              Compact corner control while Qualify, People, Path A, etc. run. Drag the grip to reposition; click to expand
              the list. Reload after changing.
            </span>
          </span>
        </label>
      </div>
    </SectionCard>
  );
}

function TestButton({ service, label }: { service: string; label: string }) {
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<string | null>(null);

  const run = async () => {
    setLoading(true);
    setResult(null);
    try {
      const r = await api.testIntegration(service);
      setResult(r.ok ? `OK — ${JSON.stringify(r).slice(0, 120)}…` : String(r.error ?? "Failed"));
    } catch (e) {
      setResult(String(e));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex flex-col gap-1">
      <button
        type="button"
        onClick={run}
        disabled={loading}
        className="rounded-xl border border-sky-200 bg-white px-3 py-2 text-xs font-semibold text-sky-800 hover:bg-sky-50 disabled:opacity-60 dark:border-sky-500/30 dark:bg-slate-900/50 dark:text-sky-200"
      >
        {loading ? <Loader2 className="inline h-3.5 w-3.5 animate-spin" /> : null} {label}
      </button>
      {result && <p className="max-w-xs text-[10px] text-slate-500">{result}</p>}
    </div>
  );
}

function LoginButton({
  provider,
  label,
  clear = false,
}: {
  provider: "careershift" | "handshake";
  label: string;
  clear?: boolean;
}) {
  const [loading, setLoading] = useState(false);

  const run = async () => {
    setLoading(true);
    try {
      const r = await api.integrationLogin(provider, clear);
      alert(r.ok ? r.message : `Failed: ${r.message}`);
    } catch (e) {
      alert(String(e));
    } finally {
      setLoading(false);
    }
  };

  return (
    <button
      type="button"
      onClick={run}
      disabled={loading}
      className="rounded-xl bg-sky-700 px-4 py-2 text-xs font-bold text-white hover:bg-sky-600 disabled:opacity-60"
    >
      {loading ? "Opening browser…" : label}
    </button>
  );
}
