"use client";

import { useCallback, useEffect, useState } from "react";
import { CalendarClock, ChevronDown, ChevronUp } from "lucide-react";
import { api, type DailyStatus } from "@/lib/api";
import { useVisibleInterval } from "@/lib/useVisibleInterval";

function ago(iso: string | null | undefined): string {
  if (!iso) return "never";
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 2) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  return hours < 48 ? `${hours} h ago` : `${Math.round(hours / 24)} days ago`;
}

/**
 * Today: what the daily routine (Scout, inbox, follow-ups) found. It runs each
 * morning from launchd; "Run now" starts the same routine. It never sends,
 * submits or drafts anything by itself.
 */
export function TodayBar() {
  const [st, setSt] = useState<DailyStatus | null>(null);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setSt(await api.daily());
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);
  useVisibleInterval(load, st?.running || st?.latest?.status === "running" ? 4000 : 60000, true);

  const run = async (skipScout: boolean) => {
    setErr(null);
    try {
      setSt(await api.runDaily(skipScout));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };

  const d = st?.latest;
  const steps = d?.steps ?? {};
  const busy = Boolean(st?.running || d?.status === "running");
  const newRoles = steps.ready?.roles?.filter((r) => r.new) ?? [];
  const failed = Object.entries(steps).filter(([, s]) => s && !s.ok);

  return (
    <div className="glass rounded-2xl px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <CalendarClock className="h-4 w-4 shrink-0 text-emerald-600" aria-hidden />
        <span className="text-sm font-semibold text-heading">Today</span>
        <span className="min-w-0 text-xs text-muted">
          {!st
            ? err ? "Unavailable" : "Checking…"
            : busy
              ? "Daily run in progress…"
              : d
                ? `${d.headline ?? d.status} · ${ago(d.finished_at ?? d.started_at)}`
                : "No daily run yet"}
          {st ? ` · ${st.schedule.installed ? `runs daily at ${st.schedule.time ?? "?"}` : "not scheduled"}` : ""}
        </span>
        <div className="ml-auto flex items-center gap-1.5">
          {d && !busy ? (
            <button
              type="button"
              onClick={() => setOpen((v) => !v)}
              className="inline-flex items-center gap-1 rounded-full px-2 py-1 text-xs font-medium text-muted hover:text-heading"
              aria-expanded={open}
            >
              {open ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              {open ? "Hide" : "Details"}
            </button>
          ) : null}
          <button
            type="button"
            onClick={() => void run(true)}
            disabled={busy || !st}
            className="rounded-full border border-slate-200 px-2.5 py-1 text-xs font-medium text-heading disabled:opacity-50 dark:border-slate-600"
            title="Inbox and follow-ups only (about a minute)"
          >
            Check inbox
          </button>
          <button
            type="button"
            onClick={() => void run(false)}
            disabled={busy || !st}
            className="btn-primary inline-flex text-xs disabled:cursor-not-allowed disabled:opacity-50"
            title="Scout, then inbox and follow-ups (5 to 10 minutes). Nothing is sent or submitted."
          >
            {busy ? "Running…" : "Run now"}
          </button>
        </div>
      </div>
      {open && d ? (
        <div className="mt-2 space-y-2 border-t border-slate-200/70 pt-2 text-xs dark:border-slate-700/70">
          {steps.interviews?.ok && steps.interviews.prepared?.length ? (
            <div>
              <p className="font-medium text-heading">Interview prep ready</p>
              <ul className="mt-0.5 space-y-0.5">
                {steps.interviews.prepared.map((r) => (
                  <li key={r.job_id}>
                    <a href={`/?job=${encodeURIComponent(r.job_id)}&step=interview`} className="text-heading hover:underline">
                      {r.company} · {r.title}
                    </a>
                    <span className="text-muted"> · next: {r.next_stage ?? r.stage}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {steps.scout ? (
            <p className="text-muted">
              <span className="font-medium text-heading">Scout:</span>{" "}
              {steps.scout.ok
                ? `${steps.scout.discovered ?? 0} postings checked, ${steps.scout.new_roles ?? 0} new roles saved` +
                  (steps.scout.error_count ? ` · ${steps.scout.error_count} source errors` : "")
                : steps.scout.error}
            </p>
          ) : null}
          {newRoles.length ? (
            <div>
              <p className="font-medium text-heading">New roles that passed the shortlist</p>
              <ul className="mt-0.5 space-y-0.5">
                {newRoles.map((r) => (
                  <li key={r.job_id}>
                    <a href={`/jobs?job=${encodeURIComponent(r.job_id)}`} className="text-heading hover:underline">
                      {r.company} · {r.title}
                    </a>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {steps.inbox ? (
            <div className="text-muted">
              <span className="font-medium text-heading">Inbox:</span>{" "}
              {!steps.inbox.ok
                ? steps.inbox.error
                : steps.inbox.skipped
                  ? steps.inbox.skipped
                  : `${steps.inbox.reply_count ?? steps.inbox.replies?.length ?? 0} replies, ${steps.inbox.status_change_count ?? steps.inbox.status_changes?.length ?? 0} status updates, ${steps.inbox.bounces ?? 0} bounces` +
                    (steps.inbox.untracked_count ? `, ${steps.inbox.untracked_count} applications to add on the Send page` : "") +
                    (steps.inbox.applied ? "" : " (preview only: set DAILY_INBOX_SYNC=true to apply)")}
              {steps.inbox.ok && steps.inbox.replies?.length ? (
                <ul className="mt-0.5">
                  {steps.inbox.replies.map((r, i) => (
                    <li key={i}>
                      {r.contact} ({r.company}) replied
                    </li>
                  ))}
                </ul>
              ) : null}
              {steps.inbox.ok && steps.inbox.status_changes?.length ? (
                <ul className="mt-0.5">
                  {steps.inbox.status_changes.map((r, i) => (
                    <li key={i}>
                      {r.company} · {r.title}: {r.change}
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
          {steps.network?.ok && (steps.network.companies || steps.network.rechecked || steps.network.drafts_fixed) ? (
            <div className="text-muted">
              <span className="font-medium text-heading">Networking:</span>{" "}
              {`${steps.network.warm_added ?? 0} recruiters and CMU alumni found at ${steps.network.companies ?? 0} companies you applied to, ${steps.network.warm_drafted ?? 0} drafts written`}
              {steps.network.rechecked
                ? ` · ${steps.network.rechecked} contacts rechecked, ${steps.network.departed ?? 0} no longer there (hidden)`
                : ""}
              {steps.network.drafts_fixed
                ? ` · ${steps.network.drafts_fixed} flagged drafts fixed${steps.network.drafts_still_flagged ? `, ${steps.network.drafts_still_flagged} still need a look` : ""}`
                : ""}
              {steps.network.warm_people?.length ? (
                <ul className="mt-0.5">
                  {steps.network.warm_people.map((p, i) => (
                    <li key={i}>
                      {p.name} ({p.why}, {p.company})
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
          {steps.followups?.ok ? (
            <p className="text-muted">
              <span className="font-medium text-heading">Follow-ups:</span>{" "}
              {steps.followups.due_count ?? 0} due, {steps.followups.upcoming_count ?? 0} this week ·{" "}
              <a href="/outreach" className="text-heading hover:underline">
                open the Send page
              </a>
            </p>
          ) : null}
          {failed.length ? (
            <p className="text-red-600">
              {failed.map(([name, s]) => `${name}: ${s?.error ?? "failed"}`).join(" · ")}
            </p>
          ) : null}
          {!st?.schedule.installed ? (
            <p className="text-muted">
              To run this every morning: <code>bash scripts/install_daily_launchd.sh 07:30</code>
            </p>
          ) : null}
        </div>
      ) : null}
      {err || st?.error ? <p className="mt-1.5 text-xs text-red-600">{err || st?.error}</p> : null}
    </div>
  );
}
