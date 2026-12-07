"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronUp, Sparkles } from "lucide-react";
import { api, type AutopilotStatus } from "@/lib/api";
import { useVisibleInterval } from "@/lib/useVisibleInterval";

/**
 * Autopilot: prepare the best new roles end to end in one click.
 * Every run ends in drafts (contacts, research, email + LinkedIn notes,
 * tailored resume, interview prep). Nothing is sent or submitted.
 */
export function AutopilotBar({ onQueued }: { onQueued?: (message: string) => void }) {
  const [status, setStatus] = useState<AutopilotStatus | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [runError, setRunError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setStatus(await api.autopilot());
      setLoadError(null);
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const activeIds = new Set(status?.active_runs.map((run) => run.job_id));
  const candidates = status?.candidates.filter((role) => !activeIds.has(role.job_id)) ?? [];
  const running = status?.active_runs?.length ?? 0;
  const held = status?.held ?? [];

  useVisibleInterval(load, 8000, !busy);

  const run = async () => {
    setBusy(true);
    setNote(null);
    setRunError(null);
    try {
      const res = await api.runAutopilot({ job_ids: candidates.map((role) => role.job_id) });
      const n = res.queued.length;
      const msg = n
        ? `Autopilot is preparing ${n} role${n === 1 ? "" : "s"} (${res.max_concurrent} at a time). Drafts appear on each role as they finish; nothing is sent.`
        : "No new roles meet the bar right now. Run Scout to find more.";
      setNote(msg);
      onQueued?.(msg);
      await load();
    } catch (e) {
      setRunError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="glass rounded-2xl px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <Sparkles className="h-4 w-4 shrink-0 text-indigo-600" aria-hidden />
        <span className="text-sm font-semibold text-heading">Autopilot</span>
        <span className="text-xs text-muted">
          {status
            ? candidates.length
              ? `${candidates.length} role${candidates.length === 1 ? "" : "s"} ready to prepare (score ≥ ${status.settings.min_score})`
              : `No new roles meet the bar (${status.settings.min_scout_relevance}/100 Scout match or ${status.settings.min_score}/5 evaluation)`
            : loadError ? "Unavailable" : "Checking…"}
          {running ? ` · ${running} running` : ""}
          {status?.held_count ? ` · ${status.held_count} need review` : ""}
        </span>
        <div className="ml-auto flex items-center gap-1.5">
          {candidates.length || held.length ? (
            <button
              type="button"
              onClick={() => setOpen((v) => !v)}
              className="inline-flex items-center gap-1 rounded-full px-2 py-1 text-xs font-medium text-muted hover:text-heading"
              aria-expanded={open}
            >
              {open ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              {open ? "Hide" : "Preview"}
            </button>
          ) : null}
          <button
            type="button"
            onClick={() => void run()}
            disabled={busy || Boolean(loadError) || !candidates.length}
            className="btn-primary inline-flex text-xs disabled:cursor-not-allowed disabled:opacity-50"
            title="Runs the full pipeline on each role. Everything ends as drafts for you to review."
          >
            {busy ? "Starting…" : candidates.length ? `Prepare ${candidates.length}` : "Prepare"}
          </button>
        </div>
      </div>
      {open && candidates.length ? (
        <ul className="mt-2 space-y-1 border-t border-slate-200/70 pt-2 dark:border-slate-700/70">
          {candidates.map((c) => (
            <li key={c.job_id} className="flex flex-wrap items-baseline gap-x-2 text-xs">
              <span className="font-medium text-heading">{c.company ?? "Company"}</span>
              <span className="text-slate-600 dark:text-slate-300">{c.title ?? "Role"}</span>
              <span className="text-muted">· {c.reason}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {open && held.length ? (
        <div className="mt-2 border-t border-slate-200/70 pt-2 dark:border-slate-700/70">
          <p className="text-xs font-semibold text-heading">Held for review</p>
          <ul className="mt-1 space-y-2">
            {held.map((role) => {
              const evidence = role.shortlist?.evidence.filter((item) => item.status !== "shortlist") ?? [];
              return (
                <li key={role.job_id} className="text-xs">
                  <a href={`/jobs?job=${encodeURIComponent(role.job_id)}`} className="font-medium text-heading hover:underline">
                    {role.company} · {role.title}
                  </a>
                  {evidence.slice(0, 3).map((item) => (
                    <p key={`${item.kind}-${item.quote}-${item.reason}`} className="text-muted">
                      {item.reason}{item.quote ? ` · “${item.quote}”` : ""}
                    </p>
                  ))}
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
      {note ? <p className="mt-1.5 text-xs text-slate-600 dark:text-slate-300">{note}</p> : null}
      {runError || loadError ? (
        <p role="alert" className="mt-1.5 text-xs text-red-600">{runError || loadError}</p>
      ) : null}
    </div>
  );
}
