"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Check, Clock, Copy, ExternalLink, Link2, Mail, Pencil, Trash2 } from "lucide-react";
import { PageHeader, SectionCard } from "@/components/signal/ui";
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
  const [showAll, setShowAll] = useState(false);
  const [followups, setFollowups] = useState<FollowupsDue | null>(null);
  const [outcomes, setOutcomes] = useState<OutreachOutcomes | null>(null);

  const load = useCallback(async () => {
    try {
      const [q, f, o] = await Promise.all([
        api.outreachQueue(limit), api.followupsDue().catch(() => null), api.outreachOutcomes().catch(() => null),
      ]);
      setQueue(q);
      setFollowups(f);
      setOutcomes(o);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [limit]);

  useEffect(() => {
    void load();
  }, [load]);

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

  return (
    <div className="mx-auto max-w-5xl space-y-4 px-4 pb-16">
      <PageHeader
        title="Send queue"
        subtitle={
          queue
            ? `Today: ${picks.length} to send` +
              (today?.sent ? ` · ${today.sent} sent today` : "") +
              ` · ${queue.draft_count} drafts across ${queue.jobs.length} roles`
            : "Loading…"
        }
        actions={
          <label className="flex items-center gap-2 text-xs text-muted">
            <input type="checkbox" checked={onlyClean} onChange={(e) => setOnlyClean(e.target.checked)} />
            Hide drafts flagged for review
          </label>
        }
      />
      {error ? <p className="text-sm text-red-600">{error}</p> : null}
      <InboxSyncBar onFinished={() => void load()} />
      {queue && today ? (
        <SectionCard
          title={`Today · ${today.sent} of ${today.target} sent`}
          description={
            picks.length
              ? "Recruiters and CMU alumni with current-employer evidence, on your best-fit roles, one or two per company."
              : today.sent >= today.target
                ? "Done for today. More drafts are below if you want to keep going."
                : "No draft passes the checks right now. Fix flagged drafts below, or prepare more roles."
          }
        >
          <div className="space-y-3">
            {picks.map((p) => {
              const draft = draftsById.get(p.draft_id);
              return draft ? (
                <div key={p.draft_id}>
                  <p className="mb-1 flex flex-wrap items-baseline gap-x-2 text-xs text-muted">
                    <span className="font-medium text-heading">{p.company} · {p.title}</span>
                    {p.warmth ? <WarmthChip label={p.warmth} /> : null}
                    {p.employment_evidence ? <span>{evidenceLine(p.employment_evidence)}</span> : null}
                  </p>
                  <DraftCard draft={draft} onDone={() => { removeDraft(draft.id); void load(); }} onUpdate={(changes) => updateDraft(draft.id, changes)} />
                </div>
              ) : null;
            })}
          </div>
        </SectionCard>
      ) : null}
      <LegacyRewriteBar onFinished={() => void load()} />
      {followups && (followups.due.length || followups.upcoming.length) ? (
        <SectionCard
          title={`Follow-ups due (${followups.due.length})`}
          description={
            `People who answered you (first), replies to people you emailed 5+ days ago with no answer, and application follow-ups.` +
            (followups.upcoming.length ? ` ${followups.upcoming.length} more due this week.` : "") +
            (followups.lapsed ? ` ${followups.lapsed} older than ${followups.window_days} days are hidden.` : "")
          }
        >
          <div className="space-y-3">
            {followups.due.map((row) => (
              <FollowupCard
                key={row.key}
                row={row}
                onDone={() =>
                  setFollowups((f) => (f ? { ...f, due: f.due.filter((r) => r.key !== row.key) } : f))
                }
              />
            ))}
          </div>
        </SectionCard>
      ) : null}
      {outcomes && (
        <SectionCard title={`Outreach outcomes · Last ${outcomes.window_days} days`}>
          <ul className="space-y-1 text-xs text-body">
            {Object.entries(outcomes.channels).map(([channel, counts]) => (
              <li key={channel}>
                {channel === "email" ? "Email" : "LinkedIn"} · {counts.sent} recorded sends · {counts.replies} recorded replies
                {channel === "email" ? ` · ${counts.bounces} bounces · ${counts.confirmed_by_gmail} sends verified by Gmail` : ""}
                {counts.undated ? ` · ${counts.undated} records lack a send date` : ""}
              </li>
            ))}
          </ul>
          {outcomes.by_warmth?.length ? (
            <p className="mt-2 text-xs text-body">
              <span className="font-medium text-heading">Who answers (all time, per person):</span>{" "}
              {outcomes.by_warmth.map((g) => `${g.warmth} ${g.replied}/${g.people}`).join(" · ")}
            </p>
          ) : null}
          <p className="mt-2 text-xs text-muted">LinkedIn counts depend on manually recorded activity.</p>
        </SectionCard>
      )}
      {queue &&
      (queue.hidden.no_address ||
        queue.hidden.already_contacted ||
        queue.hidden.not_at_company ||
        queue.hidden.undeliverable) ? (
        <p className="text-xs text-muted">
          Hidden: {queue.hidden.no_address} with no email or LinkedIn URL, {queue.hidden.already_contacted} to people
          you already contacted
          {queue.hidden.not_at_company
            ? `, ${queue.hidden.not_at_company} to people LinkedIn doesn't show at that company`
            : ""}
          {queue.hidden.undeliverable
            ? `, ${queue.hidden.undeliverable} emails to a domain with no mail server (they would bounce)`
            : ""}
          .
        </p>
      ) : null}
      {queue && queue.jobs.length ? (
        <button type="button" className="text-sm font-medium text-indigo-600 hover:underline" onClick={() => setShowAll((v) => !v)}>
          {showAll ? "Hide the other drafts" : `Show all drafts by role (${queue.draft_count - pickedIds.size})`}
        </button>
      ) : null}
      {showAll && queue?.jobs.map((job) => {
        const drafts = job.drafts.filter((d) => !pickedIds.has(d.id) && (!onlyClean || !d.needs_review));
        if (!drafts.length) return null;
        return (
          <SectionCard
            key={job.job_id}
            title={`${job.company ?? "Company"} · ${job.title ?? "Role"}`}
            description={`Fit ${job.rank}/100 · ${job.status}`}
            action={
              <Link href={`/?job=${job.job_id}&step=outreach`} className="text-xs font-medium text-indigo-600">
                Open role
              </Link>
            }
          >
            <div className="space-y-3">
              {drafts.map((d) => (
                <DraftCard key={d.id} draft={d} onDone={() => { removeDraft(d.id); void load(); }} onUpdate={(changes) => updateDraft(d.id, changes)} />
              ))}
            </div>
          </SectionCard>
        );
      })}
      {showAll && queue && limit < Math.min(queue.total_jobs ?? queue.jobs.length, 500) ? (
        <button type="button" className="btn-primary" onClick={() => setLimit((n) => Math.min(n + 40, 500))}>
          Show more roles ({(queue.total_jobs ?? limit) - limit} more)
        </button>
      ) : null}
      {queue && !queue.jobs.length ? (
        <p className="py-10 text-center text-sm text-muted">
          Nothing to send. Run Autopilot on Signal to prepare more roles.
        </p>
      ) : null}
    </div>
  );
}

function WarmthChip({ label }: { label: string }) {
  const warm = /CMU|recruiter/i.test(label);
  return (
    <span
      className={
        warm
          ? "rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-semibold text-emerald-800 dark:bg-emerald-500/20 dark:text-emerald-200"
          : "rounded-full bg-slate-100 px-2 py-0.5 text-[10px] text-slate-600 dark:bg-slate-800 dark:text-slate-300"
      }
    >
      {label}
    </span>
  );
}

function DraftCard({ draft, onDone, onUpdate }: {
  draft: QueueDraft;
  onDone: () => void;
  onUpdate: (changes: Partial<QueueDraft>) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [subject, setSubject] = useState(draft.subject ?? "");
  const [body, setBody] = useState(draft.body);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const isEmail = draft.channel === "email";

  const overLimit = !isEmail && body.length > 200;

  const composeUrl = () =>
    `https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(draft.to)}&su=${encodeURIComponent(
      subject,
    )}&body=${encodeURIComponent(body)}`;

  const save = async () => {
    setBusy(true);
    try {
      const saved = await api.editOutreach(draft.id, { subject: isEmail ? subject : null, body });
      setBody(saved.body);
      onUpdate({ ...saved, needs_review: false, legacy_template: false, voice_issues: [], low_confidence_research: false });
      setEditing(false);
      setNote("Saved");
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const rewrite = async () => {
    setBusy(true);
    setNote("Rewriting…");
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
      setNote(issues.length || lowConfidence ? "Rewritten. Review the updated draft." : "Rewritten");
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const markSent = async () => {
    setBusy(true);
    try {
      await api.updateOutreachStatus(draft.id, "sent");
      onDone();
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };

  const skip = async () => {
    setBusy(true);
    try {
      await api.deleteOutreach(draft.id);
      onDone();
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setNote("Copied");
    } catch {
      setNote("Copy failed");
    }
  };

  return (
    <div id={`draft-${draft.id}`} className="glass-nested scroll-mt-20 rounded-xl p-3">
      <div className="mb-1.5 flex flex-wrap items-center gap-2 text-xs">
        {isEmail ? <Mail className="h-3.5 w-3.5 text-indigo-600" /> : <Link2 className="h-3.5 w-3.5 text-indigo-600" />}
        <span className="font-semibold text-heading">{draft.contact_name}</span>
        {draft.warmth ? <WarmthChip label={draft.warmth} /> : null}
        <span className="text-muted">{draft.contact_title}</span>
        <span className="text-muted">→ {draft.to}</span>
        {isEmail && draft.email_guessed ? (
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] text-slate-600 dark:bg-slate-800 dark:text-slate-300">
            guessed address
          </span>
        ) : null}
        {draft.legacy_template ? (
          <span className="rounded-full bg-rose-100 px-2 py-0.5 text-[10px] font-semibold text-rose-800 dark:bg-rose-500/20 dark:text-rose-200">
            Old template: rewrite before sending
          </span>
        ) : null}
        {draft.needs_review ? (
          <span
            className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-800 dark:bg-amber-500/20 dark:text-amber-200"
            title={draft.voice_issues.join("\n") || (draft.low_confidence_research ? "Limited contact evidence" : undefined)}
          >
            Check before sending
          </span>
        ) : null}
        {!isEmail ? (
          <span
            className={
              body.length > 200
                ? "rounded-full bg-rose-100 px-2 py-0.5 text-[10px] font-semibold text-rose-800 dark:bg-rose-500/20 dark:text-rose-200"
                : "rounded-full bg-slate-100 px-2 py-0.5 text-[10px] text-slate-600 dark:bg-slate-800 dark:text-slate-300"
            }
            title="LinkedIn connection notes are capped at 200 characters on a free account"
          >
            {body.length}/200{body.length > 200 ? ": trim or Rewrite" : ""}
          </span>
        ) : null}
      </div>
      {editing ? (
        <div className="space-y-2">
          {isEmail ? (
            <input
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
            />
          ) : null}
          <textarea
            value={body}
            onChange={(e) => setBody(e.target.value)}
            rows={isEmail ? 9 : 4}
            className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
          />
        </div>
      ) : (
        <div className="space-y-1">
          {isEmail && subject ? <p className="text-sm font-medium text-heading">{subject}</p> : null}
          <p className="whitespace-pre-wrap text-sm text-slate-700 dark:text-slate-200">{body}</p>
          {draft.low_confidence_research ? (
            <p className="text-[11px] text-amber-700 dark:text-amber-300">Contact research has limited evidence. Check the personal details before using this draft.</p>
          ) : null}
          {draft.needs_review && draft.voice_issues.length ? (
            <p className="text-[11px] text-amber-700 dark:text-amber-300">{draft.voice_issues.join(" · ")}</p>
          ) : null}
        </div>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        {isEmail && draft.to ? (
          <a href={composeUrl()} target="_blank" rel="noreferrer" className="btn-primary inline-flex items-center gap-1 text-xs">
            <ExternalLink className="h-3 w-3" /> Open in Gmail
          </a>
        ) : null}
        {!isEmail && draft.linkedin_url && !overLimit && !editing ? (
          <a
            href={draft.linkedin_url}
            target="_blank"
            rel="noreferrer"
            onClick={() => void copy(body)}
            className="btn-primary inline-flex items-center gap-1 text-xs"
          >
            <ExternalLink className="h-3 w-3" /> Copy note & open LinkedIn
          </a>
        ) : null}
        <button type="button" onClick={() => void copy(isEmail ? `${subject}\n\n${body}` : body)} className="inline-flex items-center gap-1 rounded-full border border-slate-200 px-2 py-1 text-xs dark:border-slate-700">
          <Copy className="h-3 w-3" /> Copy
        </button>
        {editing ? (
          <button type="button" disabled={busy || overLimit || !body.trim()} onClick={() => void save()} className="inline-flex items-center gap-1 rounded-full border border-slate-200 px-2 py-1 text-xs dark:border-slate-700">
            Save edits
          </button>
        ) : (
          <button type="button" onClick={() => setEditing(true)} className="inline-flex items-center gap-1 rounded-full border border-slate-200 px-2 py-1 text-xs dark:border-slate-700">
            <Pencil className="h-3 w-3" /> Edit
          </button>
        )}
        <button type="button" disabled={busy} onClick={() => void rewrite()} className="inline-flex items-center gap-1 rounded-full border border-slate-200 px-2 py-1 text-xs dark:border-slate-700" title="Rewrite this draft">
          Rewrite
        </button>
        <button type="button" disabled={busy} onClick={() => void markSent()} className="inline-flex items-center gap-1 rounded-full border border-emerald-300 px-2 py-1 text-xs text-emerald-700 dark:border-emerald-500/40 dark:text-emerald-300" title="Mark this one message as sent after you sent it">
          <Check className="h-3 w-3" /> I sent it
        </button>
        <button type="button" disabled={busy} onClick={() => void skip()} className="ml-auto inline-flex items-center gap-1 rounded-full px-2 py-1 text-xs text-muted hover:text-red-600" title="Delete this draft">
          <Trash2 className="h-3 w-3" /> Skip
        </button>
        {note ? <span className="text-[11px] text-muted">{note}</span> : null}
      </div>
    </div>
  );
}


function FollowupCard({ row, onDone }: { row: FollowupDue; onDone: () => void }) {
  const [subject, setSubject] = useState(row.subject);
  const [body, setBody] = useState(row.body);
  const [draftId, setDraftId] = useState(row.draft_id ?? null);
  const [legacy, setLegacy] = useState(row.legacy_template);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const isNudge = row.type === "nudge";
  const isReply = row.type === "reply";

  const composeUrl = () =>
    `https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(row.to)}&su=${encodeURIComponent(
      subject,
    )}&body=${encodeURIComponent(body)}`;

  const write = async () => {
    setBusy(true);
    setNote("Writing…");
    try {
      const out = await api.writeDueFollowup(row);
      if ("draft_id" in out && typeof out.draft_id === "string") setDraftId(out.draft_id);
      if (out.subject) setSubject(out.subject);
      if (out.body) setBody(out.body);
      setLegacy(false);
      const issues = "voice_issues" in out && Array.isArray(out.voice_issues) ? out.voice_issues.length : 0;
      setNote(issues ? `Drafted (${issues} issue(s), check it)` : "Drafted in your voice");
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const mark = async (status: "sent" | "skipped") => {
    setBusy(true);
    try {
      await api.markDueFollowup(row, status, draftId);
      onDone();
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };

  const label = isReply
    ? `Replied ${row.replied_on}: answer them`
    : isNudge
      ? `No reply since ${row.sent_on}`
      : `${(row.kind ?? "follow-up").replace(/_/g, " ")} · due ${row.due_at}`;

  return (
    <div className="glass-nested rounded-xl p-3">
      <div className="mb-1.5 flex flex-wrap items-center gap-2 text-xs">
        <Clock className="h-3.5 w-3.5 text-indigo-600" />
        <span className="font-semibold text-heading">{row.contact_name ?? "No contact yet"}</span>
        <span className="text-muted">{row.company} · {row.title}</span>
        {row.to ? <span className="text-muted">→ {row.to}</span> : null}
        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] text-slate-600 dark:bg-slate-800 dark:text-slate-300">
          {label}
        </span>
        {legacy ? (
          <span className="rounded-full bg-rose-100 px-2 py-0.5 text-[10px] font-semibold text-rose-800 dark:bg-rose-500/20 dark:text-rose-200">
            Old template: rewrite before sending
          </span>
        ) : null}
      </div>
      {row.replying_to ? <p className="mb-1 text-[11px] text-muted">Replies to: {row.replying_to}</p> : null}
      {isReply && row.reply_snippet ? (
        <p className="mb-1.5 rounded-lg bg-emerald-50 px-2 py-1 text-xs text-emerald-900 dark:bg-emerald-500/10 dark:text-emerald-200">
          They wrote: “{row.reply_snippet}…”
        </p>
      ) : null}
      {body ? (
        editing ? (
          <div className="space-y-2">
            <input
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
            />
            <textarea
              value={body}
              onChange={(e) => setBody(e.target.value)}
              rows={7}
              className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
            />
          </div>
        ) : (
          <div className="space-y-1">
            {subject ? <p className="text-sm font-medium text-heading">{subject}</p> : null}
            <p className="whitespace-pre-wrap text-sm text-slate-700 dark:text-slate-200">{body}</p>
          </div>
        )
      ) : (
        <p className="text-sm text-muted">No draft yet.</p>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        {body && row.to && !legacy ? (
          <a href={composeUrl()} target="_blank" rel="noreferrer" className="btn-primary inline-flex items-center gap-1 text-xs">
            <ExternalLink className="h-3 w-3" /> Open in Gmail
          </a>
        ) : null}
        <button type="button" disabled={busy} onClick={() => void write()} className="inline-flex items-center gap-1 rounded-full border border-slate-200 px-2 py-1 text-xs dark:border-slate-700">
          {body ? "Rewrite" : isReply ? "Draft reply" : "Write it"}
        </button>
        {body ? (
          <button type="button" onClick={() => setEditing((v) => !v)} className="inline-flex items-center gap-1 rounded-full border border-slate-200 px-2 py-1 text-xs dark:border-slate-700">
            <Pencil className="h-3 w-3" /> {editing ? "Done" : "Edit"}
          </button>
        ) : null}
        {body ? (
          <button
            type="button"
            disabled={busy || ((isNudge || isReply) && !draftId)}
            onClick={() => void mark("sent")}
            className="inline-flex items-center gap-1 rounded-full border border-emerald-300 px-2 py-1 text-xs text-emerald-700 dark:border-emerald-500/40 dark:text-emerald-300"
            title="Mark sent after you sent it from Gmail"
          >
            <Check className="h-3 w-3" /> I sent it
          </button>
        ) : null}
        <button type="button" disabled={busy} onClick={() => void mark("skipped")} className="ml-auto inline-flex items-center gap-1 rounded-full px-2 py-1 text-xs text-muted hover:text-red-600" title="Don't follow up on this one">
          <Trash2 className="h-3 w-3" /> Skip
        </button>
        {note ? <span className="text-[11px] text-muted">{note}</span> : null}
      </div>
    </div>
  );
}

function ago(iso: string | null | undefined): string {
  if (!iso) return "never";
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 2) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  return hours < 48 ? `${hours} h ago` : `${Math.round(hours / 24)} days ago`;
}

const STATUS_LABEL: Record<string, string> = {
  applied: "Applied",
  assessment: "Assessment",
  interviewing: "Interviewing",
  rejected: "Rejected",
};

/** Current-employer evidence as one short line (search snippets carry markdown headings). */
function evidenceLine(text: string): string {
  const flat = text.replace(/#+\s*/g, "").replace(/\s+/g, " ").trim();
  return flat.length > 140 ? `${flat.slice(0, 139)}…` : flat;
}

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
      setMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="mt-2 rounded-lg border border-emerald-200/70 bg-emerald-50/40 p-2 text-xs dark:border-emerald-800/50 dark:bg-emerald-950/20">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-heading">
          {`Added ${added.jobs.length} application${added.jobs.length === 1 ? "" : "s"} from your inbox`}
        </span>
        <span className="text-muted">The emails named the role and matched nothing you track · {ago(added.at)}</span>
        <span className="ml-auto flex gap-2">
          <button type="button" onClick={() => setOpen(!open)} className="text-muted hover:text-heading">
            {open ? "Hide" : "Show"}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void undo()}
            className="rounded-full border border-slate-300 px-3 py-1 font-medium text-heading hover:bg-white/60 disabled:opacity-60 dark:border-slate-600"
          >
            {busy ? "Undoing…" : "Undo"}
          </button>
        </span>
      </div>
      {open ? (
        <ul className="mt-2 max-h-60 space-y-0.5 overflow-auto">
          {added.jobs.map((j) => (
            <li key={j.job_id}>
              <a href={`/jobs?job=${encodeURIComponent(j.job_id)}`} className="font-medium text-heading hover:underline">
                {j.company}
              </a>
              {` · ${j.title} · ${STATUS_LABEL[j.status] ?? j.status}`}
            </li>
          ))}
        </ul>
      ) : null}
      {msg ? <p className="mt-1 text-muted">{msg}</p> : null}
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
      setMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="mt-2 rounded-lg border border-amber-200/70 bg-amber-50/40 p-2 dark:border-amber-800/50 dark:bg-amber-950/20">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="font-medium text-heading">
          {`${items.length} application${items.length === 1 ? "" : "s"} in your inbox that OpenRole isn't tracking`}
        </span>
        <span className="text-muted">Adding them keeps your tracker complete and stops Scout from suggesting them again.</span>
        <span className="ml-auto flex gap-2">
          <button type="button" onClick={() => setOpen(!open)} className="text-muted hover:text-heading">
            {open ? "Hide" : "Review"}
          </button>
          <button
            type="button"
            disabled={busy || !picked.size}
            onClick={() => void add()}
            className="rounded-full bg-indigo-600 px-3 py-1 font-semibold text-white hover:bg-indigo-500 disabled:opacity-60"
          >
            {busy ? "Adding…" : `Add ${picked.size} to tracker`}
          </button>
        </span>
      </div>
      {open ? (
        <ul className="mt-2 max-h-72 space-y-1 overflow-auto text-xs">
          {items.map((i) => (
            <li key={i.key} className="flex items-start gap-2">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={picked.has(i.key)}
                onChange={(e) => {
                  const next = new Set(picked);
                  if (e.target.checked) next.add(i.key);
                  else next.delete(i.key);
                  setPicked(next);
                }}
                aria-label={`Add ${i.company} ${i.role ?? ""}`}
              />
              <span>
                <span className="font-medium text-heading">{i.company}</span>
                {" · "}
                {i.role ?? <span className="italic text-muted">role not named in the email</span>}
                <span className="text-muted">
                  {" "}
                  · {STATUS_LABEL[i.status] ?? i.status} · {i.first_at.slice(0, 10)}
                  {i.emails.length > 1 ? ` · ${i.emails.length} emails` : ""}
                </span>
                <span className="block text-[11px] text-muted">“{i.emails[i.emails.length - 1]?.subject}”</span>
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {msg ? <p className="mt-1 text-xs text-muted">{msg}</p> : null}
    </div>
  );
}

/** Read-only Gmail sync: replies, bounces and employer emails update OpenRole. */
function InboxSyncBar({ onFinished }: { onFinished: () => void }) {
  const [st, setSt] = useState<InboxStatus | null>(null);
  const [open, setOpen] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api.inboxStatus().then(setSt).catch((e) => setErr(e instanceof Error ? e.message : String(e)));
  }, []);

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

  if (!st) return err ? <p className="text-xs text-red-600">Inbox: {err}</p> : null;
  if (!st.connected.length) {
    return (
      <div className="glass-nested rounded-xl p-3 text-sm">
        <p className="font-medium text-heading">Connect your inbox (read-only)</p>
        <p className="mt-1 text-xs text-muted">
          {st.client_configured
            ? "Run python scripts/connect_gmail.py --label cmu and allow “Read your email”."
            : "Save a Google “Desktop app” OAuth client as data/secrets/gmail_oauth_client.json, then run python scripts/connect_gmail.py --label cmu."}{" "}
          OpenRole then marks replies and bounces, backfills send dates, and moves jobs on rejections, assessments and
          interview invites. It can never send, delete or change mail.
        </p>
      </div>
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
      setErr(e instanceof Error ? e.message : String(e));
    }
  };
  const list = (title: string, items: InboxItem[] | undefined, line: (i: InboxItem) => string) =>
    items && items.length ? (
      <div className="mt-2">
        <p className="text-xs font-medium text-heading">
          {title} ({items.length})
        </p>
        <ul className="mt-1 space-y-0.5 text-xs text-muted">
          {items.slice(0, 12).map((i, k) => (
            <li key={k}>{line(i)}</li>
          ))}
        </ul>
      </div>
    ) : null;
  return (
    <div className="glass-nested rounded-xl p-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span>
          <span className="font-medium text-heading">Inbox</span>{" "}
          <span className="text-muted">
            {st.connected.map((a) => a.email || a.label).join(", ")} · synced {ago(st.last_sync_at)}
            {st.last_sync_at
              ? ` · ${n("replies")} replies, ${n("status_changes")} status updates, ${n("bounces")} bounces`
              : ""}
          </span>
          {st.error || err ? <span className="ml-2 text-red-600">{st.error || err}</span> : null}
          {!st.running && !st.error
            ? (st.account_errors ?? []).map((a) => (
                <span key={a.account} className="ml-2 text-amber-700">
                  {a.account}: {a.error}
                </span>
              ))
            : null}
        </span>
        <span className="flex items-center gap-2">
          {r ? (
            <button type="button" onClick={() => setOpen(!open)} className="text-xs text-muted hover:text-heading">
              {open ? "Hide details" : "Details"}
            </button>
          ) : null}
          <button
            type="button"
            disabled={st.running}
            onClick={() => void sync()}
            className="rounded-full bg-indigo-600 px-3 py-1 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-60"
          >
            {st.running ? "Reading inbox…" : "Sync inbox"}
          </button>
        </span>
      </div>
      {st.auto_added?.jobs?.length && !st.auto_added.undone_at ? (
        <AutoAddedApplications added={st.auto_added} onChanged={(next) => { setSt(next); onFinished(); }} />
      ) : null}
      {st.untracked?.length ? <UntrackedApplications key={st.untracked.length} items={st.untracked} onChanged={(next) => { setSt(next); onFinished(); }} /> : null}
      {open && r ? (
        <div className="mt-1">
          {list("Replies", r.replies, (i) => `${i.contact} (${i.company}) · ${ago(i.at)}`)}
          {list("Job status updates", r.status_changes, (i) => `${i.company} · ${i.title}: ${i.change}`)}
          {list("Looks like you applied or heard back (check the role)", r.possible,
            (i) => `${i.company}: email says “${i.email_role ?? "?"}” (${i.kind}); OpenRole has “${i.title}”`)}
          {list("Bounced addresses (now hidden from the queue)", r.bounces, (i) => `${i.contact} · ${i.email}`)}
          {list("LinkedIn invitations accepted", r.linkedin_accepted, (i) => `${i.contact} · ${ago(i.at)}`)}
          {list("Employer emails for roles OpenRole doesn't track", r.unmatched,
            (i) => `${i.kind}: ${i.subject}`)}
          <p className="mt-2 text-[11px] text-muted">
            {r.sent_dates_backfilled} send dates filled from your Sent folder, {r.drafts_found_sent} drafts you sent by
            hand marked sent.
          </p>
        </div>
      ) : null}
    </div>
  );
}

/** One button to rewrite every old-template draft in the current voice (drafts only). */
function LegacyRewriteBar({ onFinished }: { onFinished: () => void }) {
  const [st, setSt] = useState<LegacyRewrite | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const poll = useCallback(async () => {
    try {
      setSt(await api.legacyRewriteStatus());
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void poll();
  }, [poll]);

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
    try {
      setSt(await api.startLegacyRewrite());
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };

  if (!st) return null;
  if (st.running) {
    const pct = st.total ? Math.round(((st.done ?? 0) / st.total) * 100) : 0;
    return (
      <div className="glass-nested rounded-xl p-3 text-sm">
        <p className="font-medium text-heading">
          Rewriting old drafts in your voice: {st.done ?? 0}/{st.total} people ({st.drafts ?? 0} drafts)
          {st.failed ? `, ${st.failed} failed` : ""}
        </p>
        <div className="mt-2 h-1.5 w-full rounded-full bg-slate-200 dark:bg-slate-700">
          <div className="h-1.5 rounded-full bg-indigo-500" style={{ width: `${pct}%` }} />
        </div>
        <p className="mt-1 text-xs text-muted">Nothing is sent. You can keep working; the queue refreshes when it finishes.</p>
      </div>
    );
  }
  if (!st.remaining) {
    return st.finished_at && st.total ? (
      <p className="text-xs text-muted">
        Rewrote {st.drafts ?? 0} drafts for {(st.total ?? 0) - (st.failed ?? 0)} people
        {st.failed ? ` (${st.failed} failed: ${(st.errors ?? []).slice(-1)[0] ?? ""})` : ""}.
      </p>
    ) : null;
  }
  return (
    <div className="glass-nested flex flex-wrap items-center justify-between gap-2 rounded-xl p-3 text-sm">
      <span>
        <span className="font-medium text-heading">{st.remaining} people</span> still have drafts written with the old
        template. Rewrite them all in your voice (best-fit roles first, a few minutes).
        {err ? <span className="ml-2 text-red-600">{err}</span> : null}
      </span>
      <button
        type="button"
        onClick={() => void start()}
        className="rounded-full bg-indigo-600 px-3 py-1 text-xs font-semibold text-white hover:bg-indigo-500"
      >
        Rewrite all
      </button>
    </div>
  );
}
