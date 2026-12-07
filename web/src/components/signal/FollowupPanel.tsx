"use client";

import { useState } from "react";
import { ChevronDown, Loader2, Mail, RefreshCw } from "lucide-react";
import type { FollowupItem, FollowupsPayload, Job } from "@/lib/types";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

type Props = {
  job: Job;
  onRefresh: () => void;
  onLog: (msg: string) => void;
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
    onLog(force ? "Re-seeding follow-up cadence…" : "Seeding follow-up cadence…");
    try {
      const result = await api.seedFollowups(job.id, { force });
      const n = result.followups?.items?.length ?? 0;
      onLog(
        result.seeded === false
          ? `Follow-ups already present (${n}). Use force to re-seed.`
          : `Seeded ${n} follow-up draft(s). Drafts only.`,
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
    onLog("Regenerating follow-up draft…");
    try {
      await api.draftFollowup(job.id, followupId);
      onLog("Follow-up draft updated (still draft-only)");
      onRefresh();
    } catch (e) {
      onLog(String(e));
    } finally {
      setDraftingId(null);
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-[10px] font-bold uppercase tracking-wide text-muted">Follow-ups</p>
          <p className="text-xs text-slate-500">Drafts only. You send.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => seed(false)}
            disabled={running}
            className="btn-primary inline-flex items-center gap-1.5 disabled:opacity-60"
          >
            {running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Mail className="h-3.5 w-3.5" />}
            {running ? "Seeding…" : hasFollowups ? "Refresh drafts" : "Seed follow-ups"}
          </button>
          {hasFollowups && (
            <button
              type="button"
              onClick={() => seed(true)}
              disabled={running}
              className="rounded-full border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50 disabled:opacity-60 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              Force re-seed
            </button>
          )}
        </div>
      </div>

      {!hasFollowups ? (
        <p className="text-sm text-muted">
          Mark the job Applied (or Interview) then seed. First Applied touch ~7d; max 2; thank-you ~1d.
        </p>
      ) : (
        <div className="space-y-2">
          <div className="flex flex-wrap gap-2 text-[10px] font-semibold text-slate-500">
            <span>Status: {followups?.tracker_status || "—"}</span>
            <span>·</span>
            <span>Applied: {followups?.applied_date || "—"}</span>
          </div>
          {items.map((item) => (
            <div key={item.id} className="glass-nested rounded-2xl p-3 dark:ring-indigo-500/10">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                    {(item.kind ?? "follow_up").replace(/_/g, " ")} · due {item.due_at}
                  </p>
                  <p className="text-[10px] font-bold uppercase tracking-wide text-muted">
                    {item.channel} · {item.status}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => redraft(item.id)}
                  disabled={draftingId != null}
                  className="inline-flex items-center gap-1 rounded-full border border-indigo-200 px-2.5 py-1 text-[10px] font-bold text-indigo-700 hover:bg-indigo-50 disabled:opacity-60 dark:border-indigo-800 dark:text-indigo-300"
                >
                  {draftingId === item.id ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <RefreshCw className="h-3 w-3" />
                  )}
                  Redraft
                </button>
              </div>
              {item.subject && (
                <p className="mt-2 text-xs font-semibold text-slate-700 dark:text-slate-200">
                  Subject: {item.subject}
                </p>
              )}
              {item.body ? (
                <details className="group mt-1">
                  <summary className="flex cursor-pointer list-none items-center gap-1 text-xs font-semibold text-indigo-700">
                    Body
                    <ChevronDown className="h-3.5 w-3.5 transition group-open:rotate-180" />
                  </summary>
                  <pre
                    className={cn(
                      "mt-1 max-h-40 overflow-y-auto whitespace-pre-wrap rounded-lg",
                      "bg-slate-50/80 p-2 text-xs text-slate-700 dark:bg-slate-900/40 dark:text-slate-200",
                    )}
                  >
                    {item.body}
                  </pre>
                </details>
              ) : (
                <p className="mt-1 text-xs text-muted">No body yet. Click Redraft.</p>
              )}
              {item.gmail_compose_url && (
                <a
                  href={item.gmail_compose_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="mt-2 inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-700 hover:underline dark:text-indigo-300"
                >
                  <Mail className="h-3.5 w-3.5" />
                  Open in Gmail (you send)
                </a>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
