"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import {
  Briefcase,
  Check,
  ChevronDown,
  CircleCheck,
  Clock,
  Copy,
  ExternalLink,
  Inbox,
  Link2,
  Mail,
  MessageCircleReply,
  Pencil,
  RefreshCw,
  Send,
  Trash2,
  TriangleAlert,
  Wand2,
} from "lucide-react";
import { FilterChip } from "@/components/signal/FilterControls";
import { Badge, Button, EmptyState, PageHeader, SectionCard, Skeleton } from "@/components/signal/ui";
import { cn } from "@/lib/utils";
import {
  api,
  type FollowupDue,
  type FollowupsDue,
  type InboxItem,
  type InboxStatus,
  type UntrackedApplication,
  type LegacyRewrite,
  type OutreachQueue,
  type OutreachOutcomes,
  type QueueDraft,
} from "@/lib/api";

/** Roles rendered per step in "All drafts by role" (the queue can hold hundreds of drafts). */
const ROLES_PER_STEP = 5;
/** Follow-ups shown before "Show more". */
const FOLLOWUPS_PREVIEW = 6;

/**
 * Send queue: today's few best drafts first (warm people on the best-fit roles, capped
 * at the day's target), then every ready draft by role on request. OpenRole never sends. "Open in Gmail" pre-fills a compose window you send
 * yourself; LinkedIn copies the note and opens the profile. Mark each message
 * sent from its own card.
 */
export default function OutreachQueuePage() {
  const [queue, setQueue] = useState<OutreachQueue | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [onlyClean, setOnlyClean] = useState(false);
  const [limit, setLimit] = useState(40);
  const [loadingMore, setLoadingMore] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const [visibleRoles, setVisibleRoles] = useState(ROLES_PER_STEP);
  const [showAllFollowups, setShowAllFollowups] = useState(false);
  /** undefined while the first request is in flight; null when it failed. */
  const [followups, setFollowups] = useState<FollowupsDue | null | undefined>(undefined);
  const [outcomes, setOutcomes] = useState<OutreachOutcomes | null | undefined>(undefined);

  const requestId = useRef(0);
  const load = useCallback(async () => {
    const id = ++requestId.current;
    const current = () => requestId.current === id;
    const followupsRequest = api.followupsDue().catch(() => null).then((value) => {
      if (current()) setFollowups(value);
    });
    const outcomesRequest = api.outreachOutcomes().catch(() => null).then((value) => {
      if (current()) setOutcomes(value);
    });
    await api.outreachQueue(limit).then((value) => {
      if (current()) {
        setQueue(value);
        setError(null);
      }
    }, (e) => {
      if (current()) setError(errorText(e));
    }).finally(() => {
      if (current()) setLoadingMore(false);
    });
    await Promise.all([followupsRequest, outcomesRequest]);
  }, [limit]);

  useEffect(() => {
    void load();
    return () => { requestId.current += 1; };
  }, [load]);

  const reload = useCallback(() => void load(), [load]);
  const revealMoreRoles = useCallback(() => setVisibleRoles((n) => n + ROLES_PER_STEP), []);

  const removeDraft = (id: string) =>
    setQueue((q) =>
      q
        ? {
            ...q,
            draft_count: q.draft_count - 1,
            jobs: q.jobs
              .map((j) => ({ ...j, drafts: j.drafts.filter((d) => d.id !== id) }))
              .filter((j) => j.drafts.length),
          }
        : q,
    );

  const updateDraft = (id: string, changes: Partial<QueueDraft>) =>
    setQueue((q) => q && ({
      ...q,
      jobs: q.jobs.map((job) => ({
        ...job,
        drafts: job.drafts.map((draft) => draft.id === id ? { ...draft, ...changes } : draft),
      })),
    }));

  const picks = queue?.top_picks ?? [];
  const today = queue?.today;
  const pickedIds = new Set(picks.map((p) => p.draft_id));
  const draftsById = new Map(
    (queue?.jobs ?? []).flatMap((job) => job.drafts.map((d) => [d.id, d] as const)),
  );
  const roleGroups = (queue?.jobs ?? [])
    .map((job) => ({
      job,
      drafts: job.drafts.filter((d) => !pickedIds.has(d.id) && (!onlyClean || !d.needs_review)),
    }))
    .filter((group) => group.drafts.length > 0);
  const flaggedCount = (queue?.jobs ?? []).reduce(
    (n, job) => n + job.drafts.filter((d) => !pickedIds.has(d.id) && d.needs_review).length,
    0,
  );
  const shownGroups = roleGroups.slice(0, visibleRoles);
  const moreGroups = showAll && roleGroups.length > shownGroups.length;
  const canLoadMoreRoles = Boolean(queue && limit < Math.min(queue.total_jobs ?? queue.jobs.length, 500));
  const sentinelRef = useNearViewport(revealMoreRoles, moreGroups, shownGroups.length);

  const dueFollowups = followups?.due ?? [];
  const visibleFollowups = showAllFollowups ? dueFollowups : dueFollowups.slice(0, FOLLOWUPS_PREVIEW);

  return (
    <div className="mx-auto w-full max-w-[1400px] pb-6">
      <PageHeader
        title="Send queue"
        subtitle="Send a draft in Gmail or LinkedIn, then mark it sent here."
        actions={
          queue ? (
            <p className="text-xs tabular-nums text-muted">
              <span className="font-semibold text-heading">{picks.length}</span> to send today
              <span aria-hidden className="mx-1.5">·</span>
              {queue.draft_count} drafts across {queue.jobs.length} roles
            </p>
          ) : error ? null : (
            <Skeleton className="h-3.5 w-56" />
          )
        }
      />

      <div className="mt-3 flex flex-col gap-3 xl:grid xl:grid-cols-[minmax(0,1fr)_21rem] xl:items-start">
        <div className="order-2 flex min-w-0 flex-col gap-3 xl:order-none xl:col-start-1 xl:row-start-1">
          {error ? <LoadError message={error} onRetry={reload} hasData={Boolean(queue)} /> : null}

          <LegacyRewriteBar onFinished={reload} />

          {queue && today ? (
            <SectionCard
              tight
              title="Today"
              description={
                picks.length
                  ? "Recruiters and CMU alumni with current-employer evidence, on your best-fit roles, one or two per company."
                  : today.sent >= today.target
                    ? "Done for today. More drafts are below if you want to keep going."
                    : "No draft passes the checks right now. Fix flagged drafts below, or prepare more roles."
              }
              action={<DailyProgress sent={today.sent} target={today.target} />}
            >
              {picks.length ? (
                <div className="space-y-2.5">
                  {picks.map((p) => {
                    const draft = draftsById.get(p.draft_id);
                    if (!draft) return null;
                    const role = [p.company, p.title].filter(Boolean).join(" · ");
                    return (
                      <DraftCard
                        key={p.draft_id}
                        draft={draft}
                        role={role || undefined}
                        evidence={[p.reason, p.employment_evidence && evidenceLine(p.employment_evidence)].filter(Boolean).join(" · ")}
                        warmth={draft.warmth || p.warmth}
                        defaultExpanded
                        onDone={() => {
                          removeDraft(draft.id);
                          void load();
                        }}
                        onUpdate={(changes) => updateDraft(draft.id, changes)}
                      />
                    );
                  })}
                </div>
              ) : null}
            </SectionCard>
          ) : !queue && !error ? (
            <QueueSkeleton />
          ) : null}

          {followups && (followups.due.length || followups.upcoming.length) ? (
            <SectionCard
              tight
              title="Follow-ups due"
              description={[
                "People who replied come first, then people you emailed 5 or more days ago with no answer, then application follow-ups.",
                followups.upcoming.length ? `${followups.upcoming.length} more due this week.` : "",
                followups.lapsed ? `${followups.lapsed} older than ${followups.window_days} days are hidden.` : "",
              ]
                .filter(Boolean)
                .join(" ")}
              action={
                <Badge tone={followups.due.length ? "info" : "neutral"} className="tabular-nums">
                  {followups.due.length} due
                </Badge>
              }
            >
              {visibleFollowups.length ? (
                <div className="space-y-2.5">
                  {visibleFollowups.map((row) => (
                    <FollowupCard
                      key={row.key}
                      row={row}
                      onDone={() =>
                        setFollowups((f) => (f ? { ...f, due: f.due.filter((r) => r.key !== row.key) } : f))
                      }
                    />
                  ))}
                </div>
              ) : null}
              {dueFollowups.length > visibleFollowups.length ? (
                <div className="mt-3 flex justify-center">
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<ChevronDown className="h-3.5 w-3.5" />}
                    onClick={() => setShowAllFollowups(true)}
                  >
                    Show {dueFollowups.length - visibleFollowups.length} more
                  </Button>
                </div>
              ) : null}
            </SectionCard>
          ) : null}

          {queue && queue.jobs.length ? (
            <section aria-labelledby="all-drafts-title" className="flex flex-col gap-3">
              <div className="glass flex flex-wrap items-center justify-between gap-3 rounded-2xl p-4">
                <div className="min-w-0">
                  <h2 id="all-drafts-title" className="text-sm font-semibold text-heading">
                    All drafts by role
                  </h2>
                  <p className="mt-0.5 text-xs text-muted">
                    {queue.draft_count - pickedIds.size} more drafts across {queue.jobs.length} roles, best fit first.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {showAll && flaggedCount ? (
                    <FilterChip
                      active={onlyClean}
                      onClick={() => setOnlyClean((v) => !v)}
                      title="Hide drafts flagged for review"
                    >
                      Hide flagged <span className="tabular-nums opacity-70">{flaggedCount}</span>
                    </FilterChip>
                  ) : null}
                  <Button
                    size="sm"
                    variant="secondary"
                    aria-expanded={showAll}
                    aria-controls="all-drafts-list"
                    onClick={() => setShowAll((v) => !v)}
                    icon={<ChevronDown className={cn("h-3.5 w-3.5 transition-transform", showAll && "rotate-180")} />}
                  >
                    {showAll ? "Hide drafts" : "Show drafts"}
                  </Button>
                </div>
              </div>

              {showAll ? (
                <div id="all-drafts-list" className="flex flex-col gap-3">
                  {shownGroups.map(({ job, drafts }) => (
                    <SectionCard
                      key={job.job_id}
                      tight
                      title={`${job.company ?? "Company"} · ${job.title ?? "Role"}`}
                      description={`Fit ${job.rank}/100 · ${statusLabel(job.status)} · ${drafts.length} ${drafts.length === 1 ? "draft" : "drafts"}`}
                      action={
                        <Link href={`/?job=${job.job_id}&step=outreach`} className={linkButtonClass("ghost")}>
                          Open role
                        </Link>
                      }
                    >
                      <div className="space-y-2.5">
                        {drafts.map((d) => (
                          <DraftCard
                            key={d.id}
                            draft={d}
                            onDone={() => {
                              removeDraft(d.id);
                              void load();
                            }}
                            onUpdate={(changes) => updateDraft(d.id, changes)}
                          />
                        ))}
                      </div>
                    </SectionCard>
                  ))}
                  {!roleGroups.length ? (
                    <p className="px-1 text-xs text-muted">Every remaining draft is flagged for review.</p>
                  ) : null}
                  {moreGroups ? (
                    <div ref={sentinelRef} className="flex items-center justify-center gap-2 py-1 text-xs text-muted">
                      <span className="tabular-nums">
                        Showing {shownGroups.length} of {roleGroups.length} roles
                      </span>
                      <Button size="sm" variant="ghost" onClick={revealMoreRoles}>
                        Show more
                      </Button>
                    </div>
                  ) : canLoadMoreRoles && queue ? (
                    <div className="flex justify-center py-1">
                      <Button
                        variant="secondary"
                        loading={loadingMore}
                        onClick={() => {
                          setLoadingMore(true);
                          setVisibleRoles((n) => n + ROLES_PER_STEP);
                          setLimit((n) => Math.min(n + 40, 500));
                        }}
                      >
                        Load {(queue.total_jobs ?? limit) - limit} more roles
                      </Button>
                    </div>
                  ) : null}
                </div>
              ) : null}
            </section>
          ) : null}

          {queue && !queue.jobs.length ? (
            <div className="glass rounded-2xl">
              <EmptyState
                icon={<Send className="h-4 w-4" />}
                title="Nothing to send"
                description="Run Autopilot on Signal to prepare more roles."
                action={
                  <Link href="/" className={linkButtonClass("secondary", "md")}>
                    Open Signal
                  </Link>
                }
              />
            </div>
          ) : null}
        </div>

        <aside
          aria-label="Inbox and outcomes"
          className="contents xl:col-start-2 xl:row-start-1 xl:flex xl:min-w-0 xl:flex-col xl:gap-3"
        >
          <InboxSyncBar onFinished={reload} className="order-1 xl:order-none" />
          <OutcomesCard outcomes={outcomes} className="order-3 xl:order-none" />
          {queue ? <HiddenDraftsCard hidden={queue.hidden} className="order-3 xl:order-none" /> : null}
        </aside>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ helpers */

const LINK_BUTTON_VARIANTS = {
  subtle: "bg-sky-500/10 text-sky-700 hover:bg-sky-500/15 dark:text-sky-300 dark:hover:bg-sky-500/20",
  secondary:
    "border border-slate-200/80 bg-white/60 text-slate-700 hover:border-slate-300 hover:bg-white/90 dark:border-white/10 dark:bg-white/[0.04] dark:text-slate-200 dark:hover:border-white/20 dark:hover:bg-white/[0.08]",
  ghost:
    "text-slate-600 hover:bg-slate-100/80 dark:text-slate-300 dark:hover:bg-white/[0.06]",
} as const;

/** Anchor styled like <Button> (links can't use the button component). */
function linkButtonClass(variant: keyof typeof LINK_BUTTON_VARIANTS, size: "sm" | "md" = "sm") {
  return cn(
    "inline-flex shrink-0 items-center justify-center whitespace-nowrap rounded-lg font-semibold outline-none transition",
    "focus-visible:ring-2 focus-visible:ring-sky-500/40",
    size === "sm" ? "h-7 gap-1 px-2.5 text-[11px]" : "h-8 gap-1.5 px-3 text-xs",
    LINK_BUTTON_VARIANTS[variant],
  );
}

const FIELD =
  "w-full rounded-lg border border-slate-200/80 bg-white/70 px-3 py-2 text-sm text-heading outline-none transition focus:border-sky-500/50 focus:ring-2 focus:ring-sky-500/20 dark:border-white/10 dark:bg-white/[0.04]";

const TEXT_LINK =
  "rounded text-[11px] font-medium text-sky-700 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-sky-300";

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function ago(iso: string | null | undefined): string {
  if (!iso) return "never";
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 2) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `${hours} ${hours === 1 ? "hour" : "hours"} ago`;
  return `${Math.round(hours / 24)} days ago`;
}

/** "2026-12-06" -> "Dec 6" (date-only strings are read as local dates, not UTC). */
function shortDate(value: string | null | undefined): string {
  if (!value) return "";
  const d = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T00:00:00`) : new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

const STATUS_LABEL: Record<string, string> = {
  applied: "Applied",
  assessment: "Assessment",
  interviewing: "Interviewing",
  rejected: "Rejected",
};

function statusLabel(status: string): string {
  if (STATUS_LABEL[status]) return STATUS_LABEL[status];
  const s = status.replace(/_/g, " ");
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

/** Current-employer evidence as one line (search snippets carry markdown headings). */
function evidenceLine(text: string): string {
  const flat = text.replace(/#+\s*/g, "").replace(/\s+/g, " ").trim();
  return flat.length > 400 ? `${flat.slice(0, 399)}…` : flat;
}

/** "https://www.linkedin.com/in/name" -> "linkedin.com/in/name"; emails pass through. */
function displayAddress(to: string | null | undefined): string {
  return (to ?? "").replace(/^https?:\/\/(www\.)?/i, "").replace(/\/$/, "");
}

function isLongText(text: string): boolean {
  return text.length > 320 || text.split("\n").length > 5;
}

/** Calls `onNear` when the returned element comes within ~900px of the viewport. */
function useNearViewport(onNear: () => void, active: boolean, step: number) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!active || !el || typeof IntersectionObserver === "undefined") return;
    // Re-created after each step so a still-visible sentinel keeps revealing.
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) onNear();
      },
      { rootMargin: "0px 0px 900px 0px" },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [onNear, active, step]);
  return ref;
}

type Note = { text: string; tone: "muted" | "error" } | null;

function NoteText({ note }: { note: Note }) {
  if (!note) return null;
  return (
    <span
      role={note.tone === "error" ? "alert" : "status"}
      className={cn(
        "min-w-0 truncate text-[11px]",
        note.tone === "error" ? "text-rose-600 dark:text-rose-300" : "text-muted",
      )}
      title={note.text}
    >
      {note.text}
    </span>
  );
}

function Warning({ children }: { children: ReactNode }) {
  return (
    <p className="mt-1.5 flex items-start gap-1.5 text-[11px] text-amber-700 dark:text-amber-300">
      <TriangleAlert className="mt-px h-3 w-3 shrink-0" aria-hidden />
      <span>{children}</span>
    </p>
  );
}

function WarmthBadge({ label }: { label: string }) {
  return <Badge tone={/CMU|recruiter/i.test(label) ? "success" : "neutral"}>{label}</Badge>;
}

function CardIcon({ icon, label, tone = "sky" }: { icon: ReactNode; label: string; tone?: "sky" | "emerald" }) {
  return (
    <span
      title={label}
      className={cn(
        "flex h-8 w-8 shrink-0 items-center justify-center rounded-full",
        tone === "emerald"
          ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
          : "bg-sky-500/10 text-sky-700 dark:text-sky-300",
      )}
    >
      {icon}
      <span className="sr-only">{label}</span>
    </span>
  );
}

function ActionDivider() {
  return <span aria-hidden className="mx-0.5 h-4 w-px bg-slate-500/20" />;
}

function DailyProgress({ sent, target }: { sent: number; target: number }) {
  const pct = target ? Math.min(100, Math.round((sent / target) * 100)) : 0;
  return (
    <div className="flex shrink-0 items-center gap-2 pt-0.5 text-xs text-muted">
      <span className="tabular-nums">
        <span className="font-semibold text-heading">{sent}</span> of {target} sent
      </span>
      <span
        role="progressbar"
        aria-label="Sent today"
        aria-valuemin={0}
        aria-valuemax={target}
        aria-valuenow={sent}
        className="h-1.5 w-20 overflow-hidden rounded-full bg-slate-500/15"
      >
        <span className="block h-full rounded-full bg-emerald-500" style={{ width: `${pct}%` }} />
      </span>
    </div>
  );
}

function LoadError({ message, onRetry, hasData }: { message: string; onRetry: () => void; hasData: boolean }) {
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center gap-3 rounded-2xl border border-rose-500/25 bg-rose-500/[0.06] px-4 py-3"
    >
      <TriangleAlert className="h-4 w-4 shrink-0 text-rose-600 dark:text-rose-300" aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-heading">
          {hasData ? "Couldn't refresh the send queue" : "Couldn't load the send queue"}
        </p>
        <p className="truncate text-xs text-muted" title={message}>
          {message}
        </p>
      </div>
      <Button size="sm" variant="secondary" icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={onRetry}>
        Retry
      </Button>
    </div>
  );
}

function DraftCardSkeleton() {
  return (
    <div className="glass-nested rounded-xl p-3">
      <div className="flex items-start gap-3">
        <Skeleton className="h-8 w-8 shrink-0 rounded-full" />
        <div className="min-w-0 flex-1 space-y-1.5 pt-0.5">
          <Skeleton className="h-3.5 w-40" />
          <Skeleton className="h-3 w-72 max-w-full" />
        </div>
        <Skeleton className="h-5 w-16 rounded-full" />
      </div>
      <div className="mt-3 space-y-1.5 sm:pl-11">
        <Skeleton className="h-3 w-full" />
        <Skeleton className="h-3 w-4/5" />
      </div>
      <div className="mt-3 flex gap-1.5 sm:pl-11">
        <Skeleton className="h-7 w-36 rounded-lg" />
        <Skeleton className="h-7 w-24 rounded-lg" />
        <Skeleton className="h-7 w-16 rounded-lg" />
      </div>
    </div>
  );
}

function QueueSkeleton() {
  return (
    <section aria-busy="true" aria-label="Loading today's drafts" className="glass rounded-2xl p-4">
      <div className="mb-3 flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1 space-y-2">
          <Skeleton className="h-4 w-20" />
          <Skeleton className="h-3 w-80 max-w-full" />
        </div>
        <Skeleton className="h-3 w-28" />
      </div>
      <div className="space-y-2.5">
        <DraftCardSkeleton />
        <DraftCardSkeleton />
        <DraftCardSkeleton />
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ cards */

type DraftAction = "save" | "rewrite" | "sent" | "skip";

function DraftCard({
  draft,
  role,
  evidence,
  warmth,
  defaultExpanded = false,
  onDone,
  onUpdate,
}: {
  draft: QueueDraft;
  /** "Company · Role", shown when the card is not already grouped under its role. */
  role?: string;
  /** Why this person is believed to work there now. */
  evidence?: string;
  warmth?: string;
  defaultExpanded?: boolean;
  onDone: () => void;
  onUpdate: (changes: Partial<QueueDraft>) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [subject, setSubject] = useState(draft.subject ?? "");
  const [body, setBody] = useState(draft.body);
  const [busy, setBusy] = useState<DraftAction | null>(null);
  const [note, setNote] = useState<Note>(null);
  const [expanded, setExpanded] = useState(defaultExpanded);
  const isEmail = draft.channel === "email";
  const label = warmth ?? draft.warmth;

  const overLimit = !isEmail && body.length > 200;
  const long = isLongText(body);
  const fail = (e: unknown) => setNote({ text: errorText(e), tone: "error" });

  const composeUrl = () =>
    `https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(draft.to)}&su=${encodeURIComponent(
      subject,
    )}&body=${encodeURIComponent(body)}`;

  const save = async () => {
    setBusy("save");
    try {
      const saved = await api.editOutreach(draft.id, { subject: isEmail ? subject : null, body });
      setBody(saved.body);
      onUpdate({ ...saved, needs_review: false, legacy_template: false, voice_issues: [], low_confidence_research: false });
      setEditing(false);
      setNote({ text: "Saved", tone: "muted" });
    } catch (e) {
      fail(e);
    } finally {
      setBusy(null);
    }
  };

  const cancelEdit = () => {
    setSubject(draft.subject ?? "");
    setBody(draft.body);
    setEditing(false);
  };

  const rewrite = async () => {
    setBusy("rewrite");
    setNote({ text: "Rewriting…", tone: "muted" });
    try {
      const out = await api.rewriteOutreach(draft.id);
      const fresh = isEmail ? out.email : out.linkedin;
      if (fresh?.body) setBody(fresh.body);
      if (isEmail && out.email?.subject) setSubject(out.email.subject);
      const issues = out.lint?.[draft.channel] ?? [];
      const lowConfidence = Boolean(out.low_confidence_research);
      onUpdate({ body: fresh?.body ?? body, subject: out.email?.subject ?? draft.subject,
        needs_review: Boolean(issues.length || lowConfidence), voice_issues: issues,
        low_confidence_research: lowConfidence, legacy_template: false });
      setNote({ text: issues.length || lowConfidence ? "Rewritten. Review the updated draft." : "Rewritten", tone: "muted" });
    } catch (e) {
      fail(e);
    } finally {
      setBusy(null);
    }
  };

  const markSent = async () => {
    setBusy("sent");
    try {
      await api.updateOutreachStatus(draft.id, "sent");
      onDone();
    } catch (e) {
      fail(e);
      setBusy(null);
    }
  };

  const skip = async () => {
    setBusy("skip");
    try {
      await api.deleteOutreach(draft.id);
      onDone();
    } catch (e) {
      fail(e);
      setBusy(null);
    }
  };

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setNote({ text: "Copied", tone: "muted" });
    } catch {
      setNote({ text: "Copy failed", tone: "error" });
    }
  };

  const meta = [draft.contact_title, displayAddress(draft.to)].filter(Boolean).join(" · ");
  const reviewHint =
    draft.voice_issues.join("\n") || (draft.low_confidence_research ? "Limited contact evidence" : undefined);

  return (
    <article id={`draft-${draft.id}`} className="glass-nested scroll-mt-20 rounded-xl p-3">
      <div className="flex items-start gap-3">
        <CardIcon
          icon={isEmail ? <Mail className="h-4 w-4" aria-hidden /> : <Link2 className="h-4 w-4" aria-hidden />}
          label={isEmail ? "Email" : "LinkedIn note"}
        />
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <h3 className="truncate text-sm font-semibold text-heading" title={draft.contact_name ?? undefined}>
              {draft.contact_name ?? "Unnamed contact"}
            </h3>
            {label ? <WarmthBadge label={label} /> : null}
          </div>
          {meta ? (
            <p className="mt-0.5 truncate text-xs text-muted" title={[draft.contact_title, draft.to].filter(Boolean).join(" · ")}>
              {meta}
            </p>
          ) : null}
        </div>
        <div className="flex max-w-[45%] shrink-0 flex-wrap justify-end gap-1">
          {draft.legacy_template ? (
            <Badge tone="danger" title="Written with the old template. Rewrite it before sending.">
              Old template
            </Badge>
          ) : null}
          {draft.needs_review ? (
            <Badge tone="warn" title={reviewHint}>
              Check before sending
            </Badge>
          ) : null}
          {isEmail && draft.email_guessed ? (
            <Badge tone="neutral" title="This address is a best guess. Check it before sending.">
              Guessed address
            </Badge>
          ) : null}
          {!isEmail ? (
            <Badge
              tone={overLimit ? "danger" : "neutral"}
              className="tabular-nums"
              title="LinkedIn connection notes are capped at 200 characters on a free account"
            >
              {body.length}/200{overLimit ? " · too long" : ""}
            </Badge>
          ) : null}
        </div>
      </div>

      {role || evidence ? (
        <div className="mt-2 space-y-0.5 sm:pl-11">
          {role ? (
            <p className="flex min-w-0 items-center gap-1.5 text-xs font-medium text-body">
              <Briefcase className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden />
              <span className="truncate" title={role}>
                {role}
              </span>
            </p>
          ) : null}
          {evidence ? (
            <p className="truncate text-[11px] text-muted" title={evidence}>
              <span className="font-medium text-body">Evidence</span> {evidence}
            </p>
          ) : null}
        </div>
      ) : null}

      <div className="mt-2.5 sm:pl-11">
        {editing ? (
          <div className="space-y-2">
            {isEmail ? (
              <input
                aria-label="Subject"
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                className={FIELD}
              />
            ) : null}
            <textarea
              aria-label="Message"
              value={body}
              onChange={(e) => setBody(e.target.value)}
              rows={isEmail ? 9 : 4}
              className={cn(FIELD, "leading-relaxed")}
            />
          </div>
        ) : (
          <>
            {isEmail && subject ? <p className="text-sm font-medium text-heading">{subject}</p> : null}
            <p
              className={cn(
                "whitespace-pre-wrap text-sm leading-relaxed text-body",
                isEmail && subject && "mt-1",
                long && !expanded && "line-clamp-4",
              )}
            >
              {body}
            </p>
            {long ? (
              <button
                type="button"
                aria-expanded={expanded}
                onClick={() => setExpanded((v) => !v)}
                className={cn(TEXT_LINK, "mt-1")}
              >
                {expanded ? "Show less" : "Show full message"}
              </button>
            ) : null}
            {draft.low_confidence_research ? (
              <Warning>Contact research has limited evidence. Check the personal details before using this draft.</Warning>
            ) : null}
            {draft.needs_review && draft.voice_issues.length ? <Warning>{draft.voice_issues.join(" · ")}</Warning> : null}
          </>
        )}
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-1.5 sm:pl-11">
        {isEmail && draft.to ? (
          <a
            href={composeUrl()}
            target="_blank"
            rel="noreferrer"
            className={linkButtonClass(editing ? "secondary" : "subtle")}
          >
            <ExternalLink className="h-3.5 w-3.5" aria-hidden />
            Open in Gmail
          </a>
        ) : null}
        {!isEmail && draft.linkedin_url && !overLimit && !editing ? (
          <a
            href={draft.linkedin_url}
            target="_blank"
            rel="noreferrer"
            onClick={() => void copy(body)}
            className={linkButtonClass("subtle")}
          >
            <ExternalLink className="h-3.5 w-3.5" aria-hidden />
            Copy note and open LinkedIn
          </a>
        ) : null}
        <Button
          size="sm"
          variant="secondary"
          icon={<Check className="h-3.5 w-3.5" />}
          loading={busy === "sent"}
          disabled={busy !== null}
          onClick={() => void markSent()}
          title="Mark this message as sent after you send it"
        >
          Mark sent
        </Button>
        <ActionDivider />
        {editing ? (
          <>
            <Button
              size="sm"
              variant="subtle"
              loading={busy === "save"}
              disabled={busy !== null || overLimit || !body.trim()}
              onClick={() => void save()}
            >
              Save edits
            </Button>
            <Button size="sm" variant="ghost" disabled={busy === "save"} onClick={cancelEdit}>
              Cancel
            </Button>
          </>
        ) : (
          <Button size="sm" variant="ghost" icon={<Pencil className="h-3.5 w-3.5" />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )}
        <Button
          size="sm"
          variant="ghost"
          icon={<Copy className="h-3.5 w-3.5" />}
          onClick={() => void copy(isEmail ? `${subject}\n\n${body}` : body)}
        >
          Copy
        </Button>
        <Button
          size="sm"
          variant="ghost"
          icon={<Wand2 className="h-3.5 w-3.5" />}
          loading={busy === "rewrite"}
          disabled={busy !== null}
          onClick={() => void rewrite()}
          title="Rewrite this draft"
        >
          Rewrite
        </Button>
        <NoteText note={note} />
        <Button
          size="sm"
          variant="ghost"
          icon={<Trash2 className="h-3.5 w-3.5" />}
          loading={busy === "skip"}
          disabled={busy !== null}
          onClick={() => void skip()}
          title="Skip this person and delete the draft"
          className="ml-auto hover:bg-rose-500/10 dark:hover:bg-rose-500/10"
        >
          Skip
        </Button>
      </div>
    </article>
  );
}

const FOLLOWUP_KIND_LABEL: Record<string, string> = {
  applied_first: "Application follow-up",
  applied_subsequent: "Second application follow-up",
  responded: "Follow-up after their reply",
  interview_thankyou: "Interview thank-you",
  custom: "Follow-up",
};

type FollowupAction = "write" | "sent" | "skipped";

function FollowupCard({ row, onDone }: { row: FollowupDue; onDone: () => void }) {
  const [subject, setSubject] = useState(row.subject);
  const [body, setBody] = useState(row.body);
  const [draftId, setDraftId] = useState(row.draft_id ?? null);
  const [legacy, setLegacy] = useState(row.legacy_template);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState<FollowupAction | null>(null);
  const [note, setNote] = useState<Note>(null);
  const [expanded, setExpanded] = useState(false);
  const isNudge = row.type === "nudge";
  const isReply = row.type === "reply";
  const long = isLongText(body ?? "");

  const composeUrl = () =>
    `https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(row.to)}&su=${encodeURIComponent(
      subject,
    )}&body=${encodeURIComponent(body)}`;

  const write = async () => {
    setBusy("write");
    setNote({ text: "Writing…", tone: "muted" });
    try {
      const out = await api.writeDueFollowup(row);
      if ("draft_id" in out && typeof out.draft_id === "string") setDraftId(out.draft_id);
      if (out.subject) setSubject(out.subject);
      if (out.body) setBody(out.body);
      setLegacy(false);
      const issues = "voice_issues" in out && Array.isArray(out.voice_issues) ? out.voice_issues.length : 0;
      setNote({
        text: issues ? `Drafted with ${issues} ${issues === 1 ? "issue" : "issues"} to check` : "Drafted in your voice",
        tone: "muted",
      });
    } catch (e) {
      setNote({ text: errorText(e), tone: "error" });
    } finally {
      setBusy(null);
    }
  };

  const mark = async (status: "sent" | "skipped") => {
    setBusy(status);
    try {
      await api.markDueFollowup(row, status, draftId);
      onDone();
    } catch (e) {
      setNote({ text: errorText(e), tone: "error" });
      setBusy(null);
    }
  };

  const label = isReply
    ? `Replied ${shortDate(row.replied_on)}`
    : isNudge
      ? `No reply since ${shortDate(row.sent_on)}`
      : `${FOLLOWUP_KIND_LABEL[row.kind ?? ""] ?? statusLabel(row.kind ?? "follow-up")} · due ${shortDate(row.due_at)}`;
  const role = [row.company, row.title].filter(Boolean).join(" · ");
  const meta = [role, displayAddress(row.to)].filter(Boolean).join(" · ");
  const canOpen = Boolean(body && row.to && !legacy);
  const sentBlocked = (isNudge || isReply) && !draftId;

  return (
    <article className="glass-nested rounded-xl p-3">
      <div className="flex items-start gap-3">
        <CardIcon
          icon={
            isReply ? (
              <MessageCircleReply className="h-4 w-4" aria-hidden />
            ) : (
              <Clock className="h-4 w-4" aria-hidden />
            )
          }
          label={isReply ? "They replied" : "Follow-up"}
          tone={isReply ? "emerald" : "sky"}
        />
        <div className="min-w-0 flex-1">
          <h3 className="truncate text-sm font-semibold text-heading" title={row.contact_name ?? undefined}>
            {row.contact_name ?? "No contact yet"}
          </h3>
          {meta ? (
            <p className="mt-0.5 truncate text-xs text-muted" title={[role, row.to].filter(Boolean).join(" · ")}>
              {meta}
            </p>
          ) : null}
        </div>
        <div className="flex max-w-[45%] shrink-0 flex-wrap justify-end gap-1">
          <Badge tone={isReply ? "success" : "neutral"}>{label}</Badge>
          {legacy ? (
            <Badge tone="danger" title="Written with the old template. Rewrite it before sending.">
              Old template
            </Badge>
          ) : null}
        </div>
      </div>

      <div className="mt-2.5 space-y-2 sm:pl-11">
        {row.replying_to ? (
          <p className="truncate text-[11px] text-muted" title={row.replying_to}>
            <span className="font-medium text-body">Replies to</span> {row.replying_to}
          </p>
        ) : null}
        {isReply && row.reply_snippet ? (
          <blockquote className="rounded-lg bg-emerald-500/[0.08] px-3 py-2 text-xs text-emerald-900 dark:text-emerald-100">
            <span className="font-medium">They wrote:</span> “{row.reply_snippet}…”
          </blockquote>
        ) : null}
        {body ? (
          editing ? (
            <div className="space-y-2">
              <input
                aria-label="Subject"
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                className={FIELD}
              />
              <textarea
                aria-label="Message"
                value={body}
                onChange={(e) => setBody(e.target.value)}
                rows={7}
                className={cn(FIELD, "leading-relaxed")}
              />
            </div>
          ) : (
            <div>
              {subject ? <p className="text-sm font-medium text-heading">{subject}</p> : null}
              <p
                className={cn(
                  "whitespace-pre-wrap text-sm leading-relaxed text-body",
                  subject && "mt-1",
                  long && !expanded && "line-clamp-4",
                )}
              >
                {body}
              </p>
              {long ? (
                <button
                  type="button"
                  aria-expanded={expanded}
                  onClick={() => setExpanded((v) => !v)}
                  className={cn(TEXT_LINK, "mt-1")}
                >
                  {expanded ? "Show less" : "Show full message"}
                </button>
              ) : null}
            </div>
          )
        ) : (
          <p className="text-xs text-muted">No draft yet.</p>
        )}
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-1.5 sm:pl-11">
        {canOpen ? (
          <a
            href={composeUrl()}
            target="_blank"
            rel="noreferrer"
            className={linkButtonClass(editing ? "secondary" : "subtle")}
          >
            <ExternalLink className="h-3.5 w-3.5" aria-hidden />
            Open in Gmail
          </a>
        ) : null}
        {body ? (
          <Button
            size="sm"
            variant="secondary"
            icon={<Check className="h-3.5 w-3.5" />}
            loading={busy === "sent"}
            disabled={busy !== null || sentBlocked}
            onClick={() => void mark("sent")}
            title={sentBlocked ? "Write the draft first so it can be tracked" : "Mark sent after you sent it from Gmail"}
          >
            Mark sent
          </Button>
        ) : null}
        {body ? <ActionDivider /> : null}
        <Button
          size="sm"
          variant={canOpen ? "ghost" : "subtle"}
          icon={<Wand2 className="h-3.5 w-3.5" />}
          loading={busy === "write"}
          disabled={busy !== null}
          onClick={() => void write()}
        >
          {body ? "Rewrite" : isReply ? "Draft reply" : "Write follow-up"}
        </Button>
        {body ? (
          <Button
            size="sm"
            variant="ghost"
            icon={<Pencil className="h-3.5 w-3.5" />}
            aria-pressed={editing}
            onClick={() => setEditing((v) => !v)}
          >
            {editing ? "Done" : "Edit"}
          </Button>
        ) : null}
        <NoteText note={note} />
        <Button
          size="sm"
          variant="ghost"
          icon={<Trash2 className="h-3.5 w-3.5" />}
          loading={busy === "skipped"}
          disabled={busy !== null}
          onClick={() => void mark("skipped")}
          title="Don't follow up on this one"
          className="ml-auto hover:bg-rose-500/10 dark:hover:bg-rose-500/10"
        >
          Skip
        </Button>
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ inbox */

/** Applications the inbox sync added by itself (the email named the role), with Undo. */
function AutoAddedApplications({
  added,
  onChanged,
}: {
  added: NonNullable<InboxStatus["auto_added"]>;
  onChanged: (next: InboxStatus) => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const count = added.jobs.length;
  const undo = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const res = await api.undoInboxAutoAdd(added.batch);
      setMsg(
        `Removed ${res.removed}` +
          (res.kept ? `; kept ${res.kept} you already worked on` : "") +
          ". They're listed below for you to decide.",
      );
      onChanged(res.status);
    } catch (e) {
      setMsg(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="rounded-xl bg-emerald-500/[0.07] p-3 ring-1 ring-inset ring-emerald-500/20">
      <div className="flex items-start gap-2">
        <CircleCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="text-xs font-semibold text-heading">
            Added {count} {count === 1 ? "application" : "applications"} from your inbox
          </p>
          <p className="mt-0.5 text-[11px] text-muted">
            The emails named the role and matched nothing you track. {ago(added.at)}.
          </p>
        </div>
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5 pl-5">
        <Button size="sm" variant="ghost" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Hide list" : "Show list"}
        </Button>
        <Button size="sm" variant="secondary" loading={busy} onClick={() => void undo()}>
          {busy ? "Undoing…" : "Undo"}
        </Button>
      </div>
      {open ? (
        <ul className="mt-2 max-h-60 space-y-1 overflow-auto pl-5 text-xs">
          {added.jobs.map((j) => (
            <li key={j.job_id} className="truncate" title={`${j.company} · ${j.title} · ${statusLabel(j.status)}`}>
              <Link
                href={`/jobs?job=${encodeURIComponent(j.job_id)}`}
                className="rounded font-medium text-heading outline-none hover:underline focus-visible:ring-2 focus-visible:ring-sky-500/40"
              >
                {j.company}
              </Link>
              <span className="text-muted">{` · ${j.title} · ${statusLabel(j.status)}`}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {msg ? <p className="mt-2 pl-5 text-[11px] text-muted">{msg}</p> : null}
    </div>
  );
}

/** Applications found in the inbox that OpenRole never tracked: tick and add. */
function UntrackedApplications({
  items,
  onChanged,
}: {
  items: UntrackedApplication[];
  onChanged: (next: InboxStatus) => void;
}) {
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(() => new Set(items.map((i) => i.key)));
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const add = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const res = await api.importInbox([...picked]);
      setMsg(`Added ${res.created.length} to the tracker.`);
      onChanged(res.status);
    } catch (e) {
      setMsg(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="rounded-xl bg-amber-500/[0.07] p-3 ring-1 ring-inset ring-amber-500/20">
      <div className="flex items-start gap-2">
        <Inbox className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="text-xs font-semibold text-heading">
            {`${items.length} ${items.length === 1 ? "application" : "applications"} in your inbox that OpenRole isn't tracking`}
          </p>
          <p className="mt-0.5 text-[11px] text-muted">
            Adding them keeps your tracker complete and stops Scout from suggesting them again.
          </p>
        </div>
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5 pl-5">
        <Button size="sm" variant="ghost" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Hide list" : "Review"}
        </Button>
        <Button size="sm" variant="subtle" loading={busy} disabled={!picked.size} onClick={() => void add()}>
          {busy ? "Adding…" : `Add ${picked.size} to tracker`}
        </Button>
      </div>
      {open ? (
        <ul className="mt-2 max-h-72 space-y-0.5 overflow-auto pl-3.5">
          {items.map((i) => (
            <li key={i.key}>
              <label className="flex cursor-pointer items-start gap-2 rounded-lg px-1.5 py-1 hover:bg-slate-500/[0.06]">
                <input
                  type="checkbox"
                  className="mt-0.5 h-3.5 w-3.5 shrink-0 accent-sky-600"
                  checked={picked.has(i.key)}
                  onChange={(e) => {
                    const next = new Set(picked);
                    if (e.target.checked) next.add(i.key);
                    else next.delete(i.key);
                    setPicked(next);
                  }}
                  aria-label={`Add ${i.company} ${i.role ?? ""}`}
                />
                <span className="min-w-0 text-xs">
                  <span className="font-medium text-heading">{i.company}</span>
                  <span className="text-body"> · </span>
                  {i.role ? (
                    <span className="text-body">{i.role}</span>
                  ) : (
                    <span className="italic text-muted">role not named in the email</span>
                  )}
                  <span className="block text-[11px] text-muted">
                    {statusLabel(i.status)} · {shortDate(i.first_at)}
                    {i.emails.length > 1 ? ` · ${i.emails.length} emails` : ""}
                  </span>
                  {i.emails[i.emails.length - 1]?.subject ? (
                    <span className="block truncate text-[11px] text-muted" title={i.emails[i.emails.length - 1]?.subject}>
                      “{i.emails[i.emails.length - 1]?.subject}”
                    </span>
                  ) : null}
                </span>
              </label>
            </li>
          ))}
        </ul>
      ) : null}
      {msg ? <p className="mt-2 pl-5 text-[11px] text-muted">{msg}</p> : null}
    </div>
  );
}

function InboxCardSkeleton({ className }: { className?: string }) {
  return (
    <div aria-busy="true" aria-label="Loading inbox status" className={cn("glass rounded-2xl p-4", className)}>
      <div className="flex items-start justify-between gap-3">
        <div className="space-y-2">
          <Skeleton className="h-4 w-16" />
          <Skeleton className="h-3 w-40" />
        </div>
        <Skeleton className="h-7 w-24 rounded-lg" />
      </div>
      <div className="mt-4 grid grid-cols-3 gap-1.5">
        <Skeleton className="h-11 rounded-lg" />
        <Skeleton className="h-11 rounded-lg" />
        <Skeleton className="h-11 rounded-lg" />
      </div>
    </div>
  );
}

/** Read-only Gmail sync: replies, bounces and employer emails update OpenRole. */
function InboxSyncBar({ onFinished, className }: { onFinished: () => void; className?: string }) {
  const [st, setSt] = useState<InboxStatus | null>(null);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const loadStatus = useCallback(() => {
    api.inboxStatus().then(setSt).catch((e) => setErr(errorText(e)));
  }, []);

  useEffect(() => {
    loadStatus();
  }, [loadStatus]);

  useEffect(() => {
    if (!st?.running) return;
    const t = setInterval(async () => {
      try {
        const next = await api.inboxStatus();
        setSt(next);
        if (!next.running) {
          setOpen(true);
          onFinished();
        }
      } catch {
        /* keep polling */
      }
    }, 3000);
    return () => clearInterval(t);
  }, [st?.running, onFinished]);

  if (!st) {
    if (!err) return <InboxCardSkeleton className={className} />;
    return (
      <SectionCard tight title="Inbox" className={className}>
        <p className="text-xs text-muted">Couldn&apos;t load your inbox status.</p>
        <p className="mt-0.5 truncate text-[11px] text-muted" title={err}>
          {err}
        </p>
        <Button
          size="sm"
          variant="secondary"
          className="mt-3"
          icon={<RefreshCw className="h-3.5 w-3.5" />}
          onClick={() => {
            setErr(null);
            loadStatus();
          }}
        >
          Retry
        </Button>
      </SectionCard>
    );
  }

  if (!st.connected.length) {
    return (
      <SectionCard
        id="connect-inbox"
        tight
        title="Connect your inbox"
        description="Read-only. OpenRole never sends, deletes or changes mail."
        className={className}
      >
        <p className="text-xs text-body">
          Once connected, OpenRole marks replies and bounces, fills in send dates, and moves roles forward on
          rejections, assessments and interview invites.
        </p>
        <details className="group mt-3 text-xs">
          <summary className="cursor-pointer select-none rounded font-medium text-sky-700 outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-sky-300">
            How to connect
          </summary>
          <div className="mt-2 space-y-2 text-muted">
            {st.client_configured ? (
              <p>Run this from the OpenRole folder, then allow read access to your email:</p>
            ) : (
              <p>
                Save a Google desktop-app sign-in client as{" "}
                <code className="rounded bg-slate-500/10 px-1 text-[11px]">data/secrets/gmail_oauth_client.json</code>,
                then run:
              </p>
            )}
            <code className="block rounded-lg bg-slate-500/10 px-2 py-1.5 text-[11px] text-body">
              python scripts/connect_gmail.py --label cmu
            </code>
          </div>
        </details>
      </SectionCard>
    );
  }

  const r = st.result;
  const last = st.last_result || {};
  const n = (k: string) => (typeof last[k] === "number" ? (last[k] as number) : 0);
  const sync = async () => {
    setErr(null);
    try {
      setSt(await api.syncInbox());
    } catch (e) {
      setErr(errorText(e));
    }
  };
  const accounts = st.connected.map((a) => a.email || a.label).join(", ");
  const list = (title: string, items: InboxItem[] | undefined, line: (i: InboxItem) => string) =>
    items && items.length ? (
      <div>
        <p className="text-xs font-medium text-heading">
          {title} <span className="font-normal tabular-nums text-muted">{items.length}</span>
        </p>
        <ul className="mt-1 space-y-0.5 text-[11px] text-muted">
          {items.slice(0, 12).map((i, k) => (
            <li key={k} className="truncate" title={line(i)}>
              {line(i)}
            </li>
          ))}
        </ul>
      </div>
    ) : null;
  const accountErrors = !st.running && !st.error ? (st.account_errors ?? []) : [];

  return (
    <SectionCard
      tight
      title="Inbox"
      description={accounts}
      className={className}
      action={
        <Button
          size="sm"
          variant="secondary"
          loading={st.running}
          icon={<RefreshCw className="h-3.5 w-3.5" />}
          onClick={() => void sync()}
        >
          {st.running ? "Reading inbox…" : "Sync inbox"}
        </Button>
      }
    >
      <p className="text-[11px] text-muted">
        {st.running
          ? "Reading your inbox. This can take a minute."
          : st.last_sync_at
            ? `Last synced ${ago(st.last_sync_at)}`
            : "Not synced yet"}
      </p>
      {st.last_sync_at ? (
        <dl className="mt-2 grid grid-cols-3 gap-1.5">
          {(
            [
              ["Replies", n("replies")],
              ["Status updates", n("status_changes")],
              ["Bounces", n("bounces")],
            ] as const
          ).map(([label, value]) => (
            <div key={label} className="min-w-0 rounded-lg bg-slate-500/[0.07] px-2 py-1.5">
              <dt className="truncate text-[11px] text-muted" title={label}>
                {label}
              </dt>
              <dd className="text-sm font-semibold tabular-nums text-heading">{value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {st.error || err ? (
        <p role="alert" className="mt-2 text-[11px] text-rose-600 dark:text-rose-300">
          {st.error || err}
        </p>
      ) : null}
      {accountErrors.map((a) => (
        <p key={a.account} className="mt-2 text-[11px] text-amber-700 dark:text-amber-300">
          {a.account}: {a.error}
        </p>
      ))}
      {r ? (
        <div className="mt-2">
          <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className={TEXT_LINK}>
            {open ? "Hide sync details" : "Show sync details"}
          </button>
          {open ? (
            <div className="mt-2 space-y-3">
              {list("Replies", r.replies, (i) => `${i.contact} (${i.company}) · ${ago(i.at)}`)}
              {list("Job status updates", r.status_changes, (i) => `${i.company} · ${i.title}: ${i.change}`)}
              {list(
                "Looks like you applied or heard back (check the role)",
                r.possible,
                (i) => `${i.company}: email says “${i.email_role ?? "?"}” (${i.kind}); OpenRole has “${i.title}”`,
              )}
              {list("Bounced addresses (now hidden from the queue)", r.bounces, (i) => `${i.contact} · ${i.email}`)}
              {list("LinkedIn invitations accepted", r.linkedin_accepted, (i) => `${i.contact} · ${ago(i.at)}`)}
              {list("Employer emails for roles OpenRole doesn't track", r.unmatched, (i) => `${i.kind}: ${i.subject}`)}
              <p className="text-[11px] text-muted">
                {r.sent_dates_backfilled} send dates filled from your Sent folder, {r.drafts_found_sent} drafts you sent
                by hand marked sent.
              </p>
            </div>
          ) : null}
        </div>
      ) : null}
      {(st.auto_added?.jobs?.length && !st.auto_added.undone_at) || st.untracked?.length ? (
        <div className="mt-3 space-y-2">
          {st.auto_added?.jobs?.length && !st.auto_added.undone_at ? (
            <AutoAddedApplications
              added={st.auto_added}
              onChanged={(next) => {
                setSt(next);
                onFinished();
              }}
            />
          ) : null}
          {st.untracked?.length ? (
            <UntrackedApplications
              key={st.untracked.length}
              items={st.untracked}
              onChanged={(next) => {
                setSt(next);
                onFinished();
              }}
            />
          ) : null}
        </div>
      ) : null}
    </SectionCard>
  );
}

/* ------------------------------------------------------------------ rail */

function OutcomesCard({
  outcomes,
  className,
}: {
  outcomes: OutreachOutcomes | null | undefined;
  className?: string;
}) {
  if (outcomes === undefined) {
    return (
      <div aria-busy="true" aria-label="Loading outcomes" className={cn("glass space-y-3 rounded-2xl p-4", className)}>
        <Skeleton className="h-4 w-20" />
        <Skeleton className="h-3 w-full" />
        <Skeleton className="h-3 w-full" />
        <Skeleton className="h-3 w-2/3" />
      </div>
    );
  }
  if (!outcomes) return null;
  const channels = Object.entries(outcomes.channels) as [string, OutreachOutcomes["channels"]["email"]][];
  const verified = outcomes.channels.email?.confirmed_by_gmail ?? 0;
  const undated = channels
    .filter(([, c]) => c.undated)
    .map(([channel, c]) => `${c.undated} ${channel === "email" ? "email" : "LinkedIn"}`);
  return (
    <SectionCard tight title="Outcomes" description={`Last ${outcomes.window_days} days`} className={className}>
      <table className="w-full text-xs">
        <caption className="sr-only">Sends, replies and bounces by channel</caption>
        <thead>
          <tr className="text-[11px] text-muted">
            <th scope="col" className="pb-1.5 text-left font-medium">
              Channel
            </th>
            <th scope="col" className="pb-1.5 text-right font-medium">
              Sent
            </th>
            <th scope="col" className="pb-1.5 text-right font-medium">
              Replies
            </th>
            <th scope="col" className="pb-1.5 text-right font-medium">
              Bounces
            </th>
          </tr>
        </thead>
        <tbody className="tabular-nums text-body">
          {channels.map(([channel, c]) => (
            <tr key={channel} className="border-t border-slate-500/10">
              <th scope="row" className="py-1.5 text-left font-medium text-heading">
                {channel === "email" ? "Email" : "LinkedIn"}
              </th>
              <td className="py-1.5 text-right">{c.sent}</td>
              <td className="py-1.5 text-right">{c.replies}</td>
              <td className="py-1.5 text-right">
                {channel === "email" ? c.bounces : <span className="text-muted" title="Not tracked for LinkedIn">–</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="mt-2 space-y-1 text-[11px] text-muted">
        <p>
          {verified} email {verified === 1 ? "send" : "sends"} verified in Gmail.
        </p>
        {undated.length ? <p>{undated.join(" and ")} sends have no send date, so they aren&apos;t counted.</p> : null}
        <p>LinkedIn counts depend on activity you record by hand.</p>
      </div>
      {outcomes.by_warmth?.length ? (
        <div className="mt-4">
          <p className="text-xs font-medium text-heading">Who answers</p>
          <p className="text-[11px] text-muted">All time, per person</p>
          <ul className="mt-2 space-y-1 text-xs">
            {outcomes.by_warmth.map((g) => (
              <li key={g.warmth} className="flex items-center justify-between gap-3">
                <span className="truncate text-body" title={g.warmth}>
                  {g.warmth}
                </span>
                <span className="shrink-0 tabular-nums text-muted">
                  <span className="font-medium text-heading">{g.replied}</span> of {g.people} replied
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </SectionCard>
  );
}

function HiddenDraftsCard({ hidden, className }: { hidden: OutreachQueue["hidden"]; className?: string }) {
  const rows = (
    [
      [hidden.no_address, "No email or LinkedIn profile"],
      [hidden.already_contacted, "Already contacted"],
      [hidden.not_at_company ?? 0, "Not at the company on LinkedIn"],
      [hidden.undeliverable ?? 0, "Would bounce (no mail server)"],
    ] as const
  ).filter(([count]) => count > 0);
  if (!rows.length) return null;
  return (
    <SectionCard tight title="Hidden from the queue" className={className}>
      <ul className="space-y-1 text-xs">
        {rows.map(([count, label]) => (
          <li key={label} className="flex items-center justify-between gap-3">
            <span className="text-body">{label}</span>
            <span className="shrink-0 font-medium tabular-nums text-heading">{count}</span>
          </li>
        ))}
      </ul>
    </SectionCard>
  );
}

/** One button to rewrite every old-template draft in the current voice (drafts only). */
function LegacyRewriteBar({ onFinished }: { onFinished: () => void }) {
  const [st, setSt] = useState<LegacyRewrite | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    let active = true;
    void api.legacyRewriteStatus().then((value) => {
      if (active) setSt(value);
    }, (error) => {
      if (active) setErr(errorText(error));
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!st?.running) return;
    const t = setInterval(async () => {
      try {
        const next = await api.legacyRewriteStatus();
        setSt(next);
        if (!next.running) onFinished();
      } catch {
        /* keep polling */
      }
    }, 3000);
    return () => clearInterval(t);
  }, [st?.running, onFinished]);

  const start = async () => {
    setErr(null);
    setStarting(true);
    try {
      setSt(await api.startLegacyRewrite());
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setStarting(false);
    }
  };

  if (!st) return null;
  if (st.running) {
    const pct = st.total ? Math.round(((st.done ?? 0) / st.total) * 100) : 0;
    return (
      <section aria-live="polite" className="glass rounded-2xl p-4">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
          <p className="text-sm font-medium text-heading">Rewriting old drafts in your voice</p>
          <p className="text-xs tabular-nums text-muted">
            {st.done ?? 0} of {st.total} people · {st.drafts ?? 0} drafts
            {st.failed ? ` · ${st.failed} failed` : ""}
          </p>
        </div>
        <div
          role="progressbar"
          aria-label="Rewrite progress"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct}
          className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-500/15"
        >
          <div className="h-full rounded-full bg-sky-500 transition-[width]" style={{ width: `${pct}%` }} />
        </div>
        <p className="mt-2 text-xs text-muted">Nothing is sent. You can keep working; the queue refreshes when it finishes.</p>
      </section>
    );
  }
  if (!st.remaining) {
    return st.finished_at && st.total ? (
      <p className="px-1 text-xs text-muted">
        Rewrote {st.drafts ?? 0} drafts for {(st.total ?? 0) - (st.failed ?? 0)} people
        {st.failed ? ` (${st.failed} failed: ${(st.errors ?? []).slice(-1)[0] ?? ""})` : ""}.
      </p>
    ) : null;
  }
  return (
    <section className="glass flex flex-wrap items-center gap-3 rounded-2xl p-4">
      <CardIcon icon={<Wand2 className="h-4 w-4" aria-hidden />} label="Old drafts" />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-heading">
          {st.remaining} {st.remaining === 1 ? "person still has" : "people still have"} drafts from the old template
        </p>
        <p className="mt-0.5 text-xs text-muted">
          Rewrite them all in your voice, best-fit roles first. It takes a few minutes and nothing is sent.
        </p>
        {err ? (
          <p role="alert" className="mt-1 text-xs text-rose-600 dark:text-rose-300">
            {err}
          </p>
        ) : null}
      </div>
      <Button
        size="sm"
        variant="subtle"
        loading={starting}
        icon={<Wand2 className="h-3.5 w-3.5" />}
        onClick={() => void start()}
      >
        Rewrite all
      </Button>
    </section>
  );
}
