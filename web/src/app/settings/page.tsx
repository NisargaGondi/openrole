"use client";

import { useEffect, useState, type ReactNode } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Cloud,
  Database,
  Flame,
  Globe,
  Radar,
  Search,
  Sparkles,
  Users,
} from "lucide-react";
import { api } from "@/lib/api";
import { Badge, Button, EmptyState, PageHeader, SectionCard, Skeleton } from "@/components/signal/ui";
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
  career_ops: Search,
};

/** Display names where the API name is a tool or code name. */
const CONNECTION_NAMES: Record<string, string> = {
  jobspy: "Indeed and LinkedIn",
  career_ops: "Portal scanner",
};

const CONNECTION_WHY: Record<string, string> = {
  vertex: "Optional Google models.",
  fireworks: "Runs Qualify, research and drafts.",
  jobspy: "Finds Indeed and LinkedIn roles in Scout.",
  handshake: "Campus job listings and people search.",
  careershift: "Finds alumni and people to contact.",
  apollo: "Optional contact details lookup.",
  tavily: "Web research on companies and people.",
  notion: "Optional export to Notion.",
  // The API sends "career_ops"; the old "career-ops" key never matched.
  career_ops: "Brings in roles from your company portal scanner.",
};

const SERVICE_NAMES: Record<string, string> = {
  tavily: "Tavily web search",
  apollo: "Apollo",
  careershift: "CareerShift",
  jobspy: "Indeed and LinkedIn",
  handshake: "Handshake",
};

function formatServiceLabel(key: string): string {
  if (key.startsWith("llm/")) return key.slice(4);
  return SERVICE_NAMES[key] ?? key;
}

function serviceKind(key: string): string {
  return key.startsWith("llm/") ? "AI model" : "Search and data";
}

function usd(value: number, digits = 2): string {
  return `$${value.toFixed(digits)}`;
}

function timeAgo(iso?: string): string | null {
  if (!iso) return null;
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return null;
  const min = Math.round((Date.now() - ms) / 60_000);
  if (min < 1) return "just now";
  if (min < 60) return `${min}m ago`;
  const hours = Math.round(min / 60);
  if (hours < 24) return `${hours}h ago`;
  return new Date(ms).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

const ROLE_PLAIN: Record<string, { title: string; why: string }> = {
  writing: {
    title: "Writing",
    why: "Outreach emails, LinkedIn notes and application answers.",
  },
  research: {
    title: "Research",
    why: "Company and people briefs before you write.",
  },
  ingestion: {
    title: "Reading postings",
    why: "Reads job descriptions and pulls out the requirements.",
  },
  fast: {
    title: "Quick tasks",
    why: "Short steps such as filling forms and extracting details.",
  },
  default: {
    title: "Scoring",
    why: "Qualify scores and general reasoning.",
  },
};

const DAEMON_MODES: Record<string, string> = {
  auto: "Starts when needed",
  always: "Always used",
  off: "Off",
};

type TabId = "prefs" | "models" | "connections" | "usage" | "advanced";

const TABS: { id: TabId; label: string }[] = [
  { id: "prefs", label: "Preferences" },
  { id: "models", label: "AI models" },
  { id: "connections", label: "Connections" },
  { id: "usage", label: "Usage" },
  { id: "advanced", label: "Advanced" },
];

/** On/off switch. Pair with a <label htmlFor={id}> for its name. */
function Switch({
  id,
  checked,
  onChange,
  describedBy,
}: {
  id: string;
  checked: boolean;
  onChange: (next: boolean) => void;
  describedBy?: string;
}) {
  return (
    <button
      id={id}
      type="button"
      role="switch"
      aria-checked={checked}
      aria-describedby={describedBy}
      onClick={() => onChange(!checked)}
      className="inline-flex h-7 w-10 shrink-0 items-center justify-center rounded-full outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40"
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
}: {
  id: string;
  label: string;
  hint: string;
  checked: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-4 py-3 first:pt-0 last:pb-0">
      <div className="min-w-0">
        <label htmlFor={id} className="cursor-pointer text-sm font-medium text-heading">
          {label}
        </label>
        <p id={`${id}-hint`} className="mt-0.5 text-xs text-muted">
          {hint}
        </p>
      </div>
      <Switch id={id} checked={checked} onChange={onChange} describedBy={`${id}-hint`} />
    </div>
  );
}

function InfoRow({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <div className="flex items-start justify-between gap-4 py-2.5 first:pt-0 last:pb-0">
      <div className="min-w-0">
        <p className="text-sm font-medium text-heading">{label}</p>
        {hint ? <p className="mt-0.5 text-xs text-muted">{hint}</p> : null}
      </div>
      <div className="flex shrink-0 items-center gap-2 text-right">{children}</div>
    </div>
  );
}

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
  const detail = [
    DAEMON_MODES[mode] ?? mode,
    running && pid ? `process ${pid}` : null,
    extra || null,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <div className="py-3 first:pt-0 last:pb-0">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="text-sm font-medium text-heading">{label}</p>
          <p className="mt-0.5 text-xs text-muted">{detail}</p>
        </div>
        <Badge tone={running ? "success" : "neutral"}>{running ? "Running" : "Stopped"}</Badge>
      </div>
      <details className="group mt-1.5">
        <summary className="inline-flex h-7 cursor-pointer list-none items-center rounded-lg text-[11px] font-medium text-muted outline-none hover:text-heading focus-visible:ring-2 focus-visible:ring-sky-500/40">
          Start or stop it yourself
        </summary>
        <div className="mt-1 space-y-1 rounded-xl bg-slate-500/[0.06] p-3 font-mono text-[11px] text-body dark:bg-white/[0.04]">
          <p className="break-all">{startCmd}</p>
          <p className="break-all">{stopCmd}</p>
        </div>
      </details>
    </div>
  );
}

function SettingsTabs({ tab, onChange }: { tab: TabId; onChange: (tab: TabId) => void }) {
  return (
    <div
      role="tablist"
      aria-label="Settings sections"
      className="inline-flex max-w-full flex-wrap rounded-lg bg-slate-500/10 p-0.5 dark:bg-white/[0.06]"
    >
      {TABS.map((t) => {
        const active = tab === t.id;
        return (
          <button
            key={t.id}
            id={`settings-tab-${t.id}`}
            type="button"
            role="tab"
            aria-selected={active}
            aria-controls="settings-panel"
            onClick={() => onChange(t.id)}
            className={cn(
              "inline-flex h-7 items-center rounded-md px-3 text-xs font-semibold outline-none transition-colors focus-visible:ring-2 focus-visible:ring-sky-500/40",
              active
                ? "bg-white text-heading shadow-sm dark:bg-white/[0.12]"
                : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200",
            )}
          >
            {t.label}
          </button>
        );
      })}
    </div>
  );
}

export default function SettingsPage() {
  const [data, setData] = useState<SettingsResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [tab, setTab] = useState<TabId>("prefs");

  useEffect(() => {
    let active = true;
    api
      .settings()
      .then((value) => {
        if (active) {
          setData(value);
          setLoadError(null);
        }
      })
      .catch((error: unknown) => {
        if (active) setLoadError(error instanceof Error ? error.message : String(error));
      });
    return () => {
      active = false;
    };
  }, [attempt]);

  if (loadError && !data) {
    return (
      <div className="mx-auto max-w-md py-16">
        <EmptyState
          icon={<AlertCircle className="h-4 w-4 text-rose-500" />}
          title="Couldn’t load settings"
          description="Check that the API is running, then try again."
          action={
            <Button
              onClick={() => {
                setLoadError(null);
                setAttempt((n) => n + 1);
              }}
            >
              Retry
            </Button>
          }
        />
        <p className="mt-2 truncate text-center text-[11px] text-muted" title={loadError}>
          {loadError}
        </p>
      </div>
    );
  }

  if (!data) {
    return (
      <div role="status" aria-label="Loading settings" className="mx-auto w-full max-w-3xl space-y-3">
        <Skeleton className="h-[3.75rem] w-full rounded-2xl" />
        <Skeleton className="h-8 w-96 max-w-full rounded-lg" />
        <Skeleton className="h-40 w-full rounded-2xl" />
      </div>
    );
  }

  const usage = data.usage;
  const providerName = data.llm_provider
    ? data.llm_provider.charAt(0).toUpperCase() + data.llm_provider.slice(1)
    : "Unknown";

  return (
    <div className="mx-auto w-full max-w-3xl space-y-3">
      <PageHeader title="Settings" subtitle="Live updates, AI models, connected services and usage." />

      <SettingsTabs tab={tab} onChange={setTab} />

      <div id="settings-panel" role="tabpanel" aria-labelledby={`settings-tab-${tab}`} className="space-y-3">
        {tab === "prefs" && <LiveUpdatesCard />}

        {tab === "models" && (
          <SectionCard
            title="AI models"
            description="Which model handles each kind of work."
            tight
            action={<Badge tone="info">{providerName}</Badge>}
          >
            <ul className="divide-y divide-slate-500/10 dark:divide-white/[0.06]">
              {(["writing", "research", "ingestion", "fast", "default"] as const).map((role) => {
                const plain = ROLE_PLAIN[role];
                const model = data.llm_models[role];
                return (
                  <li key={role} className="flex items-center justify-between gap-4 py-2.5 first:pt-0 last:pb-0">
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-heading">{plain.title}</p>
                      <p className="mt-0.5 text-xs text-muted">{plain.why}</p>
                    </div>
                    <code
                      className="max-w-[45%] shrink-0 truncate rounded-lg bg-slate-500/[0.08] px-2 py-1 font-mono text-xs text-heading dark:bg-white/[0.06]"
                      title={model}
                    >
                      {model || "Not set"}
                    </code>
                  </li>
                );
              })}
            </ul>
            <p className="mt-3 text-[11px] text-muted">
              Models are set on the server. Restart the API after changing them.
            </p>
          </SectionCard>
        )}

        {tab === "connections" && (
          <SectionCard
            title="Connections"
            description="Check which services are connected."
            tight
            action={
              <span className="text-[11px] tabular-nums text-muted">
                {data.integrations.filter((i) => i.ok).length} of {data.integrations.length} connected
              </span>
            }
          >
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {data.integrations.map((item) => {
                const Icon = ICONS[item.key] ?? Sparkles;
                const why = CONNECTION_WHY[item.key] ?? "Optional service.";
                const name = CONNECTION_NAMES[item.key] ?? item.name;
                return (
                  <div
                    key={item.key}
                    className="flex items-start gap-3 rounded-xl bg-slate-500/[0.05] p-3 dark:bg-white/[0.03]"
                  >
                    <span
                      className={cn(
                        "flex h-8 w-8 shrink-0 items-center justify-center rounded-lg",
                        item.ok
                          ? "bg-sky-500/10 text-sky-700 dark:text-sky-300"
                          : "bg-slate-500/10 text-slate-400",
                      )}
                    >
                      <Icon className="h-4 w-4" aria-hidden />
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <p className="truncate text-sm font-medium text-heading" title={name}>
                          {name}
                        </p>
                        <Badge
                          tone={item.ok ? "success" : "neutral"}
                          icon={item.ok ? <CheckCircle2 className="h-3 w-3" aria-hidden /> : undefined}
                        >
                          {item.ok ? "Connected" : "Not set up"}
                        </Badge>
                      </div>
                      <p className="mt-0.5 text-xs text-muted">{why}</p>
                    </div>
                  </div>
                );
              })}
            </div>
            <p className="mt-3 text-[11px] text-muted">
              To test a connection or sign in again, open Advanced.
            </p>
          </SectionCard>
        )}

        {tab === "usage" && (
          <>
            <SectionCard
              title="Estimated cost"
              description="Rough estimates from tracked API calls."
              tight
            >
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="text-3xl font-semibold text-heading">{usd(usage.total_est_cost_usd)}</span>
                <span className="text-xs text-muted">
                  across {(usage.event_count ?? 0).toLocaleString()} tracked calls
                  {usage.since
                    ? ` since ${new Date(usage.since).toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" })}`
                    : ""}
                </span>
              </div>
              {usage.last_30_days_usd != null ? (
                <p className="mt-1 text-xs text-muted">
                  <span className="font-semibold tabular-nums text-heading">{usd(usage.last_30_days_usd)}</span> in the
                  last 30 days
                </p>
              ) : null}
              {usage.services.length ? (
                <table className="mt-4 w-full text-sm">
                  <thead>
                    <tr className="border-b border-slate-500/10 text-left text-[11px] text-muted dark:border-white/[0.06]">
                      <th scope="col" className="pb-2 font-medium">
                        Service
                      </th>
                      <th scope="col" className="pb-2 text-right font-medium">
                        Calls
                      </th>
                      <th scope="col" className="pb-2 text-right font-medium">
                        Per call
                      </th>
                      <th scope="col" className="pb-2 text-right font-medium">
                        Cost
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-500/10 dark:divide-white/[0.06]">
                    {usage.services.map((s) => (
                      <tr key={s.key}>
                        <td className="py-2.5">
                          <p className="font-medium text-heading">{formatServiceLabel(s.key)}</p>
                          <p className="text-[11px] text-muted">{serviceKind(s.key)}</p>
                        </td>
                        <td className="py-2.5 text-right tabular-nums text-body">{s.calls.toLocaleString()}</td>
                        <td className="py-2.5 text-right tabular-nums text-muted">{usd(s.rate_usd, 3)}</td>
                        <td className="py-2.5 text-right font-semibold tabular-nums text-heading">
                          {usd(s.est_cost_usd)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <EmptyState title="No usage yet" description="Costs appear here once OpenRole calls a service." className="py-6" />
              )}
            </SectionCard>

            {(usage.by_job?.length ?? 0) > 0 && (
              <SectionCard title="Cost by role" tight>
                <ul className="divide-y divide-slate-500/10 dark:divide-white/[0.06]">
                  {usage.by_job!.map((j) => {
                    const name = j.job_title ?? j.company ?? "Untitled role";
                    const steps = Object.entries(j.steps)
                      .map(([k, v]) => `${k} ${usd(v, 3)}`)
                      .join(" · ");
                    return (
                      <li key={j.job_id} className="flex items-start justify-between gap-4 py-2.5 first:pt-0 last:pb-0">
                        <div className="min-w-0">
                          <p className="truncate text-sm font-medium text-heading" title={name}>
                            {name}
                          </p>
                          {steps ? (
                            <p className="truncate text-[11px] text-muted" title={steps}>
                              {steps}
                            </p>
                          ) : null}
                        </div>
                        <div className="shrink-0 text-right">
                          <p className="text-sm font-semibold tabular-nums text-heading">{usd(j.total_cost_usd, 3)}</p>
                          <p className="text-[11px] tabular-nums text-muted">{j.total_calls.toLocaleString()} calls</p>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              </SectionCard>
            )}

            {(usage.recent?.length ?? 0) > 0 && (
              <SectionCard title="Recent calls" tight>
                <ul className="max-h-72 divide-y divide-slate-500/10 overflow-y-auto pr-1 dark:divide-white/[0.06]">
                  {usage.recent!.slice(0, 15).map((e, i) => {
                    const context = [e.company, e.pipeline_step, timeAgo(e.created_at)].filter(Boolean).join(" · ");
                    return (
                      <li key={i} className="flex items-center justify-between gap-4 py-2 first:pt-0 last:pb-0">
                        <div className="min-w-0">
                          <p className="truncate text-xs font-medium text-heading">{formatServiceLabel(e.service)}</p>
                          {context ? <p className="truncate text-[11px] text-muted">{context}</p> : null}
                        </div>
                        <span className="shrink-0 text-xs tabular-nums text-body">{usd(e.est_cost_usd, 4)}</span>
                      </li>
                    );
                  })}
                </ul>
              </SectionCard>
            )}
          </>
        )}

        {tab === "advanced" && (
          <>
            {(data.careershift_daemon || data.handshake_daemon) && (
              <SectionCard
                title="Browser helpers"
                description={
                  data.browser_daemon_on_demand
                    ? "Scout and people search start and stop these when they need them."
                    : "Start these before running Scout or people search."
                }
                tight
              >
                <div className="divide-y divide-slate-500/10 dark:divide-white/[0.06]">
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
                </div>
              </SectionCard>
            )}

            <SectionCard
              title="Connection tests"
              description="Test a connection. Results also appear in Activity."
              tight
            >
              <div className="grid grid-cols-1 gap-x-4 gap-y-3 sm:grid-cols-2">
                {[
                  { id: "jobspy_indeed", label: "Test Indeed" },
                  { id: "jobspy_linkedin", label: "Test LinkedIn" },
                  { id: "apollo", label: "Test Apollo" },
                  { id: "careershift", label: "Test CareerShift" },
                ].map(({ id, label }) => (
                  <TestButton key={id} service={id} label={label} />
                ))}
              </div>
            </SectionCard>

            <SectionCard
              title="Browser sign-in"
              description="Opens Chrome on this computer so you can sign in. Your session stays on this computer."
              tight
            >
              <div className="divide-y divide-slate-500/10 dark:divide-white/[0.06]">
                <LoginRow provider="handshake" name="Handshake" />
                <LoginRow provider="careershift" name="CareerShift" />
              </div>
            </SectionCard>

            <SectionCard title="Diagnostics" tight>
              <div className="divide-y divide-slate-500/10 dark:divide-white/[0.06]">
                <InfoRow label="AI provider">
                  <span className="text-sm text-body">{providerName}</span>
                </InfoRow>
                <InfoRow label="Environment">
                  <code className="rounded-lg bg-slate-500/[0.08] px-2 py-0.5 font-mono text-xs text-heading dark:bg-white/[0.06]">
                    {data.app_env}
                  </code>
                </InfoRow>
                <InfoRow
                  label="API keys"
                  hint="Keys are set in the server’s environment file. Restart the API after changing them."
                >
                  <span className="text-xs text-muted">Server only</span>
                </InfoRow>
              </div>
            </SectionCard>
          </>
        )}
      </div>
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
      title="Live updates"
      description="What refreshes on its own while you work. Saved in this browser."
      tight
    >
      <div className="divide-y divide-slate-500/10 dark:divide-white/[0.06]">
        <ToggleRow
          id="pref-poll-activity"
          label="Refresh activity automatically"
          hint="Checks for new activity every few seconds on Jobs, Signal and notifications while this tab is open."
          checked={prefs.pollActivity}
          onChange={(v) => update({ pollActivity: v })}
        />
        <ToggleRow
          id="pref-pipeline-chip"
          label="Show pipeline progress"
          hint="A small chip in the corner while Qualify, People and other steps run. Reload the page to apply."
          checked={prefs.showPipelineBanner}
          onChange={(v) => update({ showPipelineBanner: v })}
        />
      </div>
    </SectionCard>
  );
}

function TestButton({ service, label }: { service: string; label: string }) {
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  const run = async () => {
    setLoading(true);
    setResult(null);
    try {
      const r = await api.testIntegration(service);
      if (r.ok) {
        const count = typeof r.count === "number" ? `${r.count} results` : "Working";
        setResult({ ok: true, text: count });
      } else {
        setResult({ ok: false, text: String(r.error ?? "Failed") });
      }
    } catch (e) {
      setResult({ ok: false, text: e instanceof Error ? e.message : String(e) });
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex min-w-0 items-center gap-2">
      <Button size="md" onClick={run} loading={loading}>
        {label}
      </Button>
      {result ? (
        result.ok ? (
          <Badge tone="success" icon={<CheckCircle2 className="h-3 w-3" aria-hidden />}>
            {result.text}
          </Badge>
        ) : (
          <span className="min-w-0 truncate text-[11px] text-rose-700 dark:text-rose-300" title={result.text}>
            {result.text}
          </span>
        )
      ) : null}
    </div>
  );
}

function LoginRow({ provider, name }: { provider: "careershift" | "handshake"; name: string }) {
  const [loading, setLoading] = useState<"signin" | "reset" | null>(null);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  const run = async (clear: boolean) => {
    setLoading(clear ? "reset" : "signin");
    setResult(null);
    try {
      const r = await api.integrationLogin(provider, clear);
      setResult({ ok: r.ok, text: r.message });
    } catch (e) {
      setResult({ ok: false, text: e instanceof Error ? e.message : String(e) });
    } finally {
      setLoading(null);
    }
  };

  return (
    <div className="py-3 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-medium text-heading">{name}</p>
        <div className="flex items-center gap-1.5">
          <Button
            variant="ghost"
            onClick={() => run(true)}
            loading={loading === "reset"}
            disabled={loading !== null}
            title={`Forget the saved ${name} session, then sign in again`}
          >
            Reset and sign in
          </Button>
          <Button onClick={() => run(false)} loading={loading === "signin"} disabled={loading !== null}>
            {loading === "signin" ? "Opening browser…" : `Sign in to ${name}`}
          </Button>
        </div>
      </div>
      {result ? (
        <p
          role="status"
          className={cn(
            "mt-1.5 text-[11px]",
            result.ok ? "text-emerald-700 dark:text-emerald-300" : "text-rose-700 dark:text-rose-300",
          )}
        >
          {result.text}
        </p>
      ) : null}
    </div>
  );
}
