"use client";

import { useState } from "react";
import { ChevronDown, ExternalLink, Mail, MailPlus, RefreshCw, RotateCw } from "lucide-react";
import type { FollowupItem, FollowupsPayload, Job } from "@/lib/types";
import { api } from "@/lib/api";
import { formatDay, humanizeKey } from "@/components/signal/FormattedText";
import { Button, EmptyState } from "@/components/signal/ui";
import { cn } from "@/lib/utils";

type Props = {
  job: Job;
  onRefresh: () => void;
  onLog: (msg: string) => void;
};

const ORDINALS = ["First", "Second", "Third", "Fourth", "Fifth"];

function kindLabel(item: FollowupItem): string {
  switch (item.kind) {
    case "applied_first":
    case "applied_subsequent": {
      const n = item.sequence ?? (item.kind === "applied_first" ? 1 : 2);
      return ORDINALS[n - 1] ? `${ORDINALS[n - 1]} follow-up` : `Follow-up ${n}`;
    }
    case "responded":
    case "responded_initial":
    case "responded_subsequent":
      return "Follow-up after their reply";
    case "interview_thankyou":
      return "Interview thank-you";
    case "custom":
    case undefined:
      return "Follow-up";
    default:
      return humanizeKey(item.kind);
  }
}

const STATUS_LABELS: Record<string, string> = {
  applied: "Applied",
  responded: "Responded",
  interview: "Interviewing",
};

export function FollowupPanel({ job, onRefresh, onLog }: Props) {
  const [running, setRunning] = useState(false);
  const [draftingId, setDraftingId] = useState<string | null>(null);
  const followups: FollowupsPayload | null | undefined = job.followups;
  const items: FollowupItem[] = followups?.items ?? [];
  const hasFollowups = items.length > 0;

  const seed = async (force = false) => {
    if (running) return;
    setRunning(true);
    onLog(force ? "Rebuilding follow-up drafts…" : "Creating follow-up drafts…");
    try {
      const result = await api.seedFollowups(job.id, { force });
      const n = result.followups?.items?.length ?? 0;
      onLog(
        result.seeded === false
          ? `Follow-ups already exist (${n}).`
          : `Created ${n} follow-up ${n === 1 ? "draft" : "drafts"}. Nothing is sent.`,
      );
      onRefresh();
    } catch (e) {
      onLog(String(e));
    } finally {
      setRunning(false);
    }
  };

  const redraft = async (followupId?: string) => {
    if (draftingId) return;
    setDraftingId(followupId ?? "__first__");
    onLog("Redrafting follow-up…");
    try {
      await api.draftFollowup(job.id, followupId);
      onLog("Follow-up redrafted. It is still a draft.");
      onRefresh();
    } catch (e) {
      onLog(String(e));
    } finally {
      setDraftingId(null);
    }
  };

  if (!hasFollowups) {
    return (
      <EmptyState
        icon={<MailPlus className="h-4 w-4" />}
        title="No follow-ups yet"
        description="Move this role to Applied or Interview first. You get up to two follow-ups about a week apart after applying, and a thank-you the day after an interview. Drafts only; you send them."
        action={
          <Button
            variant="primary"
            icon={<MailPlus className="h-3.5 w-3.5" />}
            loading={running}
            onClick={() => void seed(false)}
          >
            {running ? "Creating…" : "Create follow-ups"}
          </Button>
        }
      />
    );
  }

  const status = followups?.tracker_status;
  const statusLabel = status ? (STATUS_LABELS[status] ?? humanizeKey(status)) : null;
  const appliedOn = followups?.applied_date ? formatDay(followups.applied_date) : null;
  const statusLine =
    status === "applied" && appliedOn
      ? `Applied ${appliedOn}`
      : [statusLabel, appliedOn ? `applied ${appliedOn}` : null].filter(Boolean).join(" · ");

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-muted">
          {statusLine ? `${statusLine.charAt(0).toUpperCase()}${statusLine.slice(1)}. ` : null}
          Drafts only. You send them.
        </p>
        <Button
          variant="secondary"
          size="sm"
          icon={<RotateCw className="h-3.5 w-3.5" />}
          loading={running}
          onClick={() => void seed(true)}
          title="Plan the schedule again and redraft every message"
        >
          {running ? "Rebuilding…" : "Rebuild drafts"}
        </Button>
      </div>

      <ul className="space-y-2">
        {items.map((item) => (
          <li key={item.id} className="glass-nested rounded-xl p-3">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="text-sm font-semibold text-heading">{kindLabel(item)}</p>
                <p className="mt-0.5 text-xs tabular-nums text-muted">
                  {[
                    item.due_at ? `Due ${formatDay(item.due_at)}` : null,
                    item.channel ? humanizeKey(item.channel) : null,
                    item.status ? humanizeKey(item.status) : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              </div>
              <Button
                variant="ghost"
                size="sm"
                icon={<RefreshCw className="h-3.5 w-3.5" />}
                loading={draftingId === item.id}
                disabled={draftingId != null}
                onClick={() => void redraft(item.id)}
              >
                Redraft
              </Button>
            </div>

            {item.subject ? (
              <p className="mt-2 text-xs text-muted">
                Subject: <span className="font-medium text-heading">{item.subject}</span>
              </p>
            ) : null}

            {item.body ? (
              <details className="group mt-1.5">
                <summary
                  className={cn(
                    "-ml-1 inline-flex h-7 cursor-pointer list-none items-center gap-1 rounded-lg px-1 text-xs font-medium text-slate-600 outline-none transition-colors",
                    "hover:text-slate-900 focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-slate-300 dark:hover:text-white [&::-webkit-details-marker]:hidden",
                  )}
                >
                  <ChevronDown aria-hidden className="h-3.5 w-3.5 transition group-open:rotate-180" />
                  Message
                </summary>
                <div className="mt-1 max-h-72 max-w-[75ch] overflow-y-auto whitespace-pre-wrap rounded-lg bg-slate-500/[0.05] p-3 text-sm leading-relaxed text-body dark:bg-white/[0.03]">
                  {item.body}
                </div>
              </details>
            ) : (
              <p className="mt-2 text-xs text-muted">No message yet. Use Redraft to write one.</p>
            )}

            {item.gmail_compose_url ? (
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <a
                  href={item.gmail_compose_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className={cn(
                    "inline-flex h-7 items-center gap-1 rounded-lg border border-slate-200/80 bg-white/60 px-2.5 text-[11px] font-semibold text-slate-700 outline-none transition",
                    "hover:border-slate-300 hover:bg-white/90 focus-visible:ring-2 focus-visible:ring-sky-500/40",
                    "dark:border-white/10 dark:bg-white/[0.04] dark:text-slate-200 dark:hover:border-white/20 dark:hover:bg-white/[0.08]",
                  )}
                >
                  <Mail aria-hidden className="h-3.5 w-3.5" />
                  Open in Gmail
                  <ExternalLink aria-hidden className="h-3 w-3 opacity-60" />
                </a>
                <span className="text-[11px] text-muted">You press send.</span>
              </div>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
