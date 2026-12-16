"use client";

import { useCallback, useId, useState, type ReactNode } from "react";
import Link from "next/link";
import { AlertCircle, CalendarClock, ChevronDown, Inbox, Loader2, Play, RotateCw } from "lucide-react";
import { Badge, Button, Skeleton } from "@/components/signal/ui";
import { api, type DailyStatus } from "@/lib/api";
import { useVisibleInterval } from "@/lib/useVisibleInterval";
import { cn } from "@/lib/utils";

function ago(iso: string | null | undefined): string {
  if (!iso) return "never";
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 2) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `${hours} ${hours === 1 ? "hour" : "hours"} ago`;
  return `${Math.round(hours / 24)} days ago`;
}

/** "11:11" -> "11:11 AM" in the user's locale. */
function clockTime(hhmm: string | null): string | null {
  const m = hhmm?.match(/^(\d{1,2}):(\d{2})/);
  if (!m) return hhmm;
  const d = new Date(2000, 0, 1, Number(m[1]), Number(m[2]));
  return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function plural(n: number, one: string, many: string) {
  return n === 1 ? one : many;
}

const STEP_NAMES: Record<string, string> = {
  scout: "Scout",
  inbox: "Inbox",
  ready: "Shortlist",
  interviews: "Interview prep",
  network: "Networking",
  followups: "Follow-ups",
};

function Stat({ value, label, children }: { value: number; label: string; children?: ReactNode }) {
  return (
    <div className="flex items-baseline gap-1.5 whitespace-nowrap">
      <span className={cn("text-sm font-semibold tabular-nums", value ? "text-heading" : "text-muted")}>
        {value.toLocaleString()}
      </span>
      <span className="text-xs text-muted">{label}</span>
      {children}
    </div>
  );
}

function DetailBlock({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <p className="mb-0.5 text-xs font-semibold text-heading">{title}</p>
      <div className="space-y-1 text-xs text-muted">{children}</div>
    </div>
  );
}

const LINK = "rounded text-body underline-offset-2 hover:text-heading hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40";

/**
 * Today: what the daily routine (Scout, inbox, follow-ups) found. It runs every
 * morning on a schedule; "Run now" starts the same routine. It never sends,
 * submits or drafts anything by itself. Renders as a row; the page supplies the card.
 */
export function TodayBar({ className }: { className?: string }) {
  const detailsId = useId();
  const [st, setSt] = useState<DailyStatus | null>(null);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [starting, setStarting] = useState<"inbox" | "all" | null>(null);

  const load = useCallback(async () => {
    try {
      setSt(await api.daily());
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, []);

  // Polls immediately on mount, then every minute (every 4 s while a run is in progress).
  useVisibleInterval(load, st?.running || st?.latest?.status === "running" ? 4000 : 60000, true);

  const run = async (skipScout: boolean) => {
    setErr(null);
    setStarting(skipScout ? "inbox" : "all");
    try {
      setSt(await api.runDaily(skipScout));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setStarting(null);
    }
  };

  const d = st?.latest;
  const steps = d?.steps ?? {};
  const busy = Boolean(st?.running || d?.status === "running");
  const newRoles = steps.ready?.roles?.filter((r) => r.new) ?? [];
  const failed = Object.entries(steps).filter(([, s]) => s && !s.ok);

  const inbox = steps.inbox;
  const inboxOk = Boolean(inbox?.ok && !inbox.skipped);
  const replies = inbox?.reply_count ?? inbox?.replies?.length ?? 0;
  const statusUpdates = inbox?.status_change_count ?? inbox?.status_changes?.length ?? 0;
  const toAdd = inbox?.untracked_count ?? 0;
  const rolesReady = steps.ready?.ok ? (steps.ready.count ?? steps.ready.roles?.length ?? 0) : null;
  const readyToApply = steps.ready?.ok ? (steps.ready.ready_to_apply ?? null) : null;
  const gmailMissing = Boolean(inbox?.ok && inbox.skipped);
  const newCount = steps.ready?.new_count ?? newRoles.length;
  const followupsDue = steps.followups?.ok ? (steps.followups.due_count ?? 0) : null;
  const schedule = st
    ? st.schedule.installed
      ? `Daily at ${clockTime(st.schedule.time) ?? "a set time"}`
      : "Not scheduled"
    : null;
  const finishedAt = d?.finished_at ?? d?.started_at;
  const errorText = err || st?.error;

  let stats: ReactNode;
  if (!st) {
    stats = err ? (
      <p className="flex items-center gap-1.5 text-xs text-muted" title={err}>
        <AlertCircle className="h-3.5 w-3.5 shrink-0 text-rose-500" aria-hidden />
        Couldn&apos;t load today&apos;s summary.
      </p>
    ) : (
      <div className="flex items-center gap-4" aria-label="Loading today's summary">
        <Skeleton className="h-3.5 w-24" />
        <Skeleton className="h-3.5 w-16" />
        <Skeleton className="h-3.5 w-28" />
        <Skeleton className="h-3.5 w-24" />
      </div>
    );
  } else if (!d) {
    stats = <p className="text-xs text-muted">No daily check yet. Run it once to see new roles, replies and follow-ups.</p>;
  } else {
    stats = (
      <>
        {readyToApply ? (
          <Link href="/jobs?stage=pipeline_complete" className="-my-1 rounded py-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40">
            <Stat value={readyToApply} label="ready to apply" />
          </Link>
        ) : null}
        {rolesReady != null ? (
          <Stat value={rolesReady} label={plural(rolesReady, "strong match to prepare", "strong matches to prepare")}>
            {newCount ? <Badge tone="success">{newCount} new</Badge> : null}
          </Stat>
        ) : null}
        {inboxOk ? <Stat value={replies} label={plural(replies, "reply", "replies")} /> : null}
        {inboxOk && statusUpdates ? (
          <Stat value={statusUpdates} label={plural(statusUpdates, "status update", "status updates")} />
        ) : null}
        {inboxOk && toAdd ? (
          <Stat value={toAdd} label={plural(toAdd, "application to add", "applications to add")} />
        ) : null}
        {followupsDue != null ? <Stat value={followupsDue} label={plural(followupsDue, "follow-up due", "follow-ups due")} /> : null}
        {gmailMissing ? (
          <Link
            href="/outreach#connect-inbox"
            className="-my-1 flex items-center gap-1 rounded py-1 text-xs text-amber-700 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-amber-300"
            title="Replies and status updates weren't checked. See how to connect Gmail on the Send page."
          >
            <AlertCircle className="h-3.5 w-3.5" aria-hidden />
            Gmail not connected
          </Link>
        ) : null}
        {failed.length ? (
          <span className="flex items-center gap-1 text-xs text-rose-600 dark:text-rose-400">
            <AlertCircle className="h-3.5 w-3.5" aria-hidden />
            {failed.length} {plural(failed.length, "step", "steps")} failed
          </span>
        ) : null}
      </>
    );
  }

  return (
    <div className={cn("px-3 py-2", className)}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
        <div className="order-1 flex w-24 shrink-0 items-center gap-2">
          <CalendarClock className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden />
          <h2 className="text-sm font-semibold text-heading">Today</h2>
        </div>

        <div className="order-3 flex w-full min-w-0 flex-wrap items-center gap-x-5 gap-y-1 xl:order-2 xl:w-auto xl:flex-1">
          {stats}
        </div>

        <div className="order-2 ml-auto flex shrink-0 items-center gap-1.5 xl:order-3">
          {st ? (
            <span
              className="mr-1 hidden whitespace-nowrap text-[11px] text-muted sm:inline"
              title={finishedAt ? `Last run ${new Date(finishedAt).toLocaleString()}` : undefined}
            >
              {busy ? (
                <span className="inline-flex items-center gap-1.5">
                  <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
                  Running now
                </span>
              ) : d ? (
                `Updated ${ago(finishedAt)}`
              ) : null}
              {schedule ? `${busy || d ? " · " : ""}${schedule}` : null}
            </span>
          ) : null}

          {!st && err ? (
            <Button variant="ghost" size="sm" icon={<RotateCw className="h-3.5 w-3.5" />} onClick={() => void load()}>
              Retry
            </Button>
          ) : null}

          {d && !busy ? (
            <Button
              variant="ghost"
              size="sm"
              aria-expanded={open}
              aria-controls={detailsId}
              onClick={() => setOpen((v) => !v)}
              icon={<ChevronDown className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-180")} />}
            >
              Details
            </Button>
          ) : null}

          {st && !busy ? (
            <>
              <Button
                variant="ghost"
                size="sm"
                loading={starting === "inbox"}
                disabled={starting != null}
                icon={<Inbox className="h-3.5 w-3.5" />}
                onClick={() => void run(true)}
                title="Gmail, follow-ups and today's list (skips Scout). Takes about a minute."
              >
                Check inbox
              </Button>
              <Button
                variant="secondary"
                size="sm"
                loading={starting === "all"}
                disabled={starting != null}
                icon={<Play className="h-3.5 w-3.5" />}
                onClick={() => void run(false)}
                title="Scout, then inbox and follow-ups. Takes 5 to 10 minutes. Nothing is sent or submitted."
              >
                Run now
              </Button>
            </>
          ) : null}
        </div>
      </div>

      {open && d && !busy ? (
        <div
          id={detailsId}
          className="mt-2.5 grid gap-x-6 gap-y-3 border-t border-slate-200/70 pt-2.5 sm:grid-cols-2 xl:grid-cols-3 dark:border-white/10"
        >
          {steps.scout ? (
            <DetailBlock title="Scout">
              <p>
                {steps.scout.ok
                  ? `${(steps.scout.discovered ?? 0).toLocaleString()} postings checked, ${steps.scout.new_roles ?? 0} new ${plural(steps.scout.new_roles ?? 0, "role", "roles")} saved` +
                    (steps.scout.error_count
                      ? `. ${steps.scout.error_count} ${plural(steps.scout.error_count, "source", "sources")} had errors.`
                      : ".")
                  : steps.scout.error}
              </p>
            </DetailBlock>
          ) : null}

          {newRoles.length ? (
            <DetailBlock title="New roles that passed the shortlist">
              <ul className="space-y-0.5">
                {newRoles.map((r) => (
                  <li key={r.job_id} className="truncate">
                    <Link href={`/jobs?job=${encodeURIComponent(r.job_id)}`} className={LINK} title={`${r.company} · ${r.title}`}>
                      {r.company} · {r.title}
                    </Link>
                  </li>
                ))}
              </ul>
            </DetailBlock>
          ) : null}

          {inbox ? (
            <DetailBlock title="Inbox">
              {!inbox.ok ? (
                <p>{inbox.error}</p>
              ) : inbox.skipped ? (
                <p>{inbox.skipped}</p>
              ) : (
                <>
                  <p>
                    {replies} {plural(replies, "reply", "replies")}, {statusUpdates}{" "}
                    {plural(statusUpdates, "status update", "status updates")}, {inbox.bounces ?? 0}{" "}
                    {plural(inbox.bounces ?? 0, "bounce", "bounces")}.
                    {inbox.applied ? null : " Preview only, so inbox changes were not saved."}
                  </p>
                  {toAdd ? (
                    <p>
                      {toAdd} {plural(toAdd, "application", "applications")} to add on the{" "}
                      <Link href="/outreach" className={LINK}>
                        Send page
                      </Link>
                      .
                    </p>
                  ) : null}
                  {inbox.replies?.length ? (
                    <ul className="space-y-0.5">
                      {inbox.replies.map((r, i) => (
                        <li key={i}>
                          {r.contact} ({r.company}) replied
                        </li>
                      ))}
                    </ul>
                  ) : null}
                  {inbox.status_changes?.length ? (
                    <ul className="space-y-0.5">
                      {inbox.status_changes.map((r, i) => (
                        <li key={i}>
                          {r.company} · {r.title}: {r.change}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </>
              )}
            </DetailBlock>
          ) : null}

          {steps.followups?.ok ? (
            <DetailBlock title="Follow-ups">
              <p>
                {steps.followups.due_count ?? 0} due, {steps.followups.upcoming_count ?? 0} later this week.{" "}
                <Link href="/outreach" className={LINK}>
                  Open Send
                </Link>
              </p>
            </DetailBlock>
          ) : null}

          {steps.network?.ok && (steps.network.companies || steps.network.rechecked || steps.network.drafts_fixed) ? (
            <DetailBlock title="Networking">
              {steps.network.companies ? (
                <p>
                  {steps.network.warm_added ?? 0} recruiters and CMU alumni found at {steps.network.companies}{" "}
                  {plural(steps.network.companies, "company", "companies")} you applied to, {steps.network.warm_drafted ?? 0}{" "}
                  {plural(steps.network.warm_drafted ?? 0, "draft", "drafts")} written.
                </p>
              ) : null}
              {steps.network.rechecked ? (
                <p>
                  {steps.network.rechecked} contacts rechecked, {steps.network.departed ?? 0} no longer there and hidden.
                </p>
              ) : null}
              {steps.network.drafts_fixed ? (
                <p>
                  {steps.network.drafts_fixed} flagged {plural(steps.network.drafts_fixed, "draft", "drafts")} fixed
                  {steps.network.drafts_still_flagged
                    ? `, ${steps.network.drafts_still_flagged} still ${plural(steps.network.drafts_still_flagged, "needs", "need")} a look.`
                    : "."}
                </p>
              ) : null}
              {steps.network.warm_people?.length ? (
                <ul className="space-y-0.5">
                  {steps.network.warm_people.map((p, i) => (
                    <li key={i}>
                      {p.name} ({p.why}, {p.company})
                    </li>
                  ))}
                </ul>
              ) : null}
            </DetailBlock>
          ) : null}

          {steps.interviews?.ok && steps.interviews.prepared?.length ? (
            <DetailBlock title="Interview prep ready">
              <ul className="space-y-0.5">
                {steps.interviews.prepared.map((r) => (
                  <li key={r.job_id} className="truncate">
                    <Link href={`/?job=${encodeURIComponent(r.job_id)}&step=interview`} className={LINK}>
                      {r.company} · {r.title}
                    </Link>
                    <span> · next: {r.next_stage ?? r.stage}</span>
                  </li>
                ))}
              </ul>
            </DetailBlock>
          ) : null}

          {failed.length ? (
            <DetailBlock title="Needs attention">
              {failed.map(([name, s]) => (
                <p key={name} className="text-rose-600 dark:text-rose-400">
                  {STEP_NAMES[name] ?? name}: {s?.error ?? "failed"}
                </p>
              ))}
            </DetailBlock>
          ) : null}

          {!st?.schedule.installed ? (
            <DetailBlock title="Schedule">
              <p>Not scheduled yet. Use Run now whenever you want a fresh summary.</p>
            </DetailBlock>
          ) : null}
        </div>
      ) : null}

      {errorText && st ? (
        <p role="alert" className="mt-1.5 flex items-center gap-1.5 text-xs text-rose-600 dark:text-rose-400">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden />
          <span className="min-w-0 truncate" title={errorText}>
            {errorText}
          </span>
        </p>
      ) : null}
    </div>
  );
}
