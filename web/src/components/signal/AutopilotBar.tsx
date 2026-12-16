"use client";

import { useCallback, useId, useState, type ReactNode } from "react";
import Link from "next/link";
import { AlertCircle, ChevronDown, Loader2, Radar, RotateCw, Sparkles } from "lucide-react";
import { Badge, Button, Skeleton } from "@/components/signal/ui";
import { api, type AutopilotStatus } from "@/lib/api";
import { useVisibleInterval } from "@/lib/useVisibleInterval";
import { cn } from "@/lib/utils";

function scoreTone(score: number) {
  return score >= 4 ? "success" : score >= 3.5 ? "warn" : "neutral";
}

const LINK =
  "rounded underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40";

/**
 * Autopilot: prepare the best new roles end to end in one click.
 * Every run ends in drafts (contacts, research, email + LinkedIn notes,
 * tailored resume, interview prep). Nothing is sent or submitted.
 * Renders as a row; the page supplies the card.
 */
export function AutopilotBar({
  onQueued,
  className,
}: {
  onQueued?: (message: string) => void;
  className?: string;
}) {
  const previewId = useId();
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

  const activeIds = new Set(status?.active_runs.map((run) => run.job_id));
  const candidates = status?.candidates.filter((role) => !activeIds.has(role.job_id)) ?? [];
  const running = status?.active_runs?.length ?? 0;
  const held = status?.held ?? [];
  const heldCount = status?.held_count ?? held.length;

  // Polls immediately on mount, then every 8 s (paused while a run is being queued).
  useVisibleInterval(load, 8000, !busy);

  const run = async () => {
    setBusy(true);
    setNote(null);
    setRunError(null);
    try {
      const res = await api.runAutopilot({ job_ids: candidates.map((role) => role.job_id) });
      const n = res.queued.length;
      const msg = n
        ? `Autopilot is preparing ${n} role${n === 1 ? "" : "s"}, ${res.max_concurrent} at a time. Drafts appear on each role as they finish. Nothing is sent.`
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

  const canPreview = candidates.length > 0 || held.length > 0;
  const error = runError || (status ? loadError : null);

  let summary: ReactNode;
  if (!status) {
    summary = loadError ? (
      <p className="flex items-center gap-1.5 text-xs text-muted" title={loadError}>
        <AlertCircle className="h-3.5 w-3.5 shrink-0 text-rose-500" aria-hidden />
        Couldn&apos;t check for roles to prepare.
      </p>
    ) : (
      <div className="flex min-w-0 flex-1 items-center gap-4" aria-label="Checking for roles to prepare">
        <Skeleton className="h-3.5 w-full max-w-40" />
        <Skeleton className="hidden h-3.5 w-24 sm:block" />
      </div>
    );
  } else {
    summary = (
      <>
        {candidates.length ? (
          <div className="flex items-baseline gap-1.5 whitespace-nowrap">
            <span className="text-sm font-semibold tabular-nums text-heading">{candidates.length}</span>
            <span className="text-xs text-muted">
              {candidates.length === 1 ? "role ready to prepare" : "roles ready to prepare"}
            </span>
            <span className="hidden text-[11px] text-muted sm:inline">· score {status.settings.min_score} or higher</span>
          </div>
        ) : running ? null : (
          <p className="min-w-0 text-xs text-muted">
            Nothing new to prepare. Roles qualify with a score of {status.settings.min_score} or a Scout match of{" "}
            {status.settings.min_scout_relevance}.
          </p>
        )}
        {running ? (
          <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-xs text-body">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-600 dark:text-sky-400" aria-hidden />
            Preparing {running} {running === 1 ? "role" : "roles"}
          </span>
        ) : null}
        {heldCount ? (
          <div className="flex items-baseline gap-1.5 whitespace-nowrap">
            <span className="text-sm font-semibold tabular-nums text-heading">{heldCount.toLocaleString()}</span>
            <span className="text-xs text-muted">held for review</span>
          </div>
        ) : null}
      </>
    );
  }

  return (
    <div className={cn("px-3 py-2", className)}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
        <div className="order-1 flex w-24 shrink-0 items-center gap-2">
          <Sparkles className="h-4 w-4 shrink-0 text-sky-600 dark:text-sky-400" aria-hidden />
          <h2 className="text-sm font-semibold text-heading">Autopilot</h2>
        </div>

        {/* Same row order as Today: on narrow screens the numbers drop below the buttons. */}
        <div className="order-3 flex w-full min-w-0 flex-wrap items-center gap-x-5 gap-y-1 xl:order-2 xl:w-auto xl:flex-1">
          {summary}
        </div>

        <div className="order-2 ml-auto flex shrink-0 items-center gap-1.5 xl:order-3">
          {!status && loadError ? (
            <Button variant="ghost" size="sm" icon={<RotateCw className="h-3.5 w-3.5" />} onClick={() => void load()}>
              Retry
            </Button>
          ) : null}
          {canPreview ? (
            <Button
              variant="ghost"
              size="sm"
              aria-expanded={open}
              aria-controls={previewId}
              onClick={() => setOpen((v) => !v)}
              icon={<ChevronDown className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-180")} />}
            >
              Preview
            </Button>
          ) : null}
          {candidates.length ? (
            <Button
              variant="secondary"
              size="sm"
              loading={busy}
              icon={<Sparkles className="h-3.5 w-3.5" />}
              onClick={() => void run()}
              title="Runs the full pipeline on each role. Everything ends as drafts for you to review."
            >
              {busy ? "Starting…" : `Prepare ${candidates.length}`}
            </Button>
          ) : status && !running ? (
            <Link
              href="/scout"
              className="inline-flex h-7 items-center gap-1 rounded-lg px-2.5 text-[11px] font-semibold text-slate-600 outline-none transition hover:bg-slate-100/80 hover:text-slate-900 focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-slate-300 dark:hover:bg-white/[0.06] dark:hover:text-white"
            >
              <Radar className="h-3.5 w-3.5" aria-hidden />
              Open Scout
            </Link>
          ) : null}
        </div>
      </div>

      {open && canPreview ? (
        <div
          id={previewId}
          className="mt-2.5 grid gap-x-6 gap-y-3 border-t border-slate-200/70 pt-2.5 lg:grid-cols-2 dark:border-white/10"
        >
          {candidates.length ? (
            <div className="min-w-0">
              <p className="mb-1 text-xs font-semibold text-heading">Ready to prepare</p>
              <ul className="space-y-0.5">
                {candidates.map((c) => (
                  <li key={c.job_id} className="flex min-w-0 items-center gap-2 text-xs">
                    <Link
                      href={`/jobs?job=${encodeURIComponent(c.job_id)}`}
                      className={cn(LINK, "min-w-0 flex-1 truncate")}
                      title={`${c.company ?? "Company"} · ${c.title ?? "Role"}`}
                    >
                      <span className="font-medium text-heading">{c.company ?? "Company"}</span>{" "}
                      <span className="text-muted">{c.title ?? "Role"}</span>
                    </Link>
                    {c.eval_score != null ? (
                      <Badge tone={scoreTone(c.eval_score)} title={c.reason}>
                        {c.eval_score.toFixed(1)}
                      </Badge>
                    ) : (
                      <span className="shrink-0 text-[11px] text-muted">{c.reason}</span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {held.length ? (
            <div className="min-w-0">
              <p className="mb-1 text-xs font-semibold text-heading">
                Held for review <span className="font-normal tabular-nums text-muted">{heldCount.toLocaleString()}</span>
              </p>
              <ul className="max-h-48 space-y-1.5 overflow-y-auto overscroll-contain pr-1">
                {held.map((role) => {
                  const evidence = role.shortlist?.evidence.filter((item) => item.status !== "shortlist") ?? [];
                  return (
                    <li key={role.job_id} className="min-w-0 text-xs">
                      <Link
                        href={`/jobs?job=${encodeURIComponent(role.job_id)}`}
                        className={cn(LINK, "block truncate font-medium text-heading")}
                        title={`${role.company} · ${role.title}`}
                      >
                        {role.company} · {role.title}
                      </Link>
                      {evidence.slice(0, 3).map((item) => (
                        <p key={`${item.kind}-${item.quote}-${item.reason}`} className="text-muted">
                          {item.reason}
                          {item.quote ? ` · “${item.quote}”` : ""}
                        </p>
                      ))}
                    </li>
                  );
                })}
              </ul>
              {heldCount > held.length ? (
                <p className="mt-1 text-[11px] text-muted">
                  Showing {held.length} of {heldCount.toLocaleString()}.
                </p>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}

      {note ? <p className="mt-1.5 text-xs text-body">{note}</p> : null}
      {error ? (
        <p role="alert" className="mt-1.5 flex items-center gap-1.5 text-xs text-rose-600 dark:text-rose-400">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden />
          <span className="min-w-0 truncate" title={error}>
            {error}
          </span>
        </p>
      ) : null}
    </div>
  );
}
