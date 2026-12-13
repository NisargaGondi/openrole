"use client";

import { useCallback, useEffect, useId, useRef, useState, useSyncExternalStore } from "react";
import Link from "next/link";
import { Bell, CircleAlert, CircleCheck, Circle, Loader2, RefreshCw, TriangleAlert } from "lucide-react";
import { api } from "@/lib/api";
import { usePipelineRun } from "@/components/signal/PipelineRunProvider";
import { pipelineStageLabel } from "@/lib/pipelineRun";
import { loadLiveUpdatePrefs, loadNotifSeenId, markNotifsSeen } from "@/lib/uiPrefs";
import type { ActivityLine } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useVisibleInterval } from "@/lib/useVisibleInterval";
import { Button, EmptyState, Skeleton } from "@/components/signal/ui";

/** Round icon button used in the top bar (search, theme, notifications). */
export const NAV_ICON_BUTTON = cn(
  "relative inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full outline-none transition",
  "text-[color:var(--text-muted)] hover:bg-slate-900/[0.06] hover:text-[color:var(--text-heading)]",
  "focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:hover:bg-white/[0.08]",
);

const noopSubscribe = () => () => {};

function LineIcon({ level }: { level: string }) {
  if (level === "ok") return <CircleCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-500" aria-label="Done" />;
  if (level === "err") return <CircleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-500" aria-label="Error" />;
  if (level === "warn") return <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-500" aria-label="Warning" />;
  return <Circle className="mt-1 h-2.5 w-2.5 shrink-0 fill-sky-400/40 text-sky-400" aria-hidden />;
}

export function NotificationsPanel() {
  const [open, setOpen] = useState(false);
  const [lines, setLines] = useState<ActivityLine[]>([]);
  const [loaded, setLoaded] = useState(false);
  const storedSeenId = useSyncExternalStore(noopSubscribe, loadNotifSeenId, () => 0);
  const [seenOverride, setSeenOverride] = useState<number | null>(null);
  const seenId = seenOverride ?? storedSeenId;
  const pollActivity = useSyncExternalStore(
    noopSubscribe,
    () => loadLiveUpdatePrefs().pollActivity,
    () => false,
  );
  const [loadError, setLoadError] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelId = useId();
  const { activeRuns } = usePipelineRun();

  const refresh = useCallback(() => {
    api
      .activity()
      .then((a) => {
        setLines(a.lines.slice(-8).reverse());
        setLoadError(null);
      })
      .catch((e) => setLoadError(e instanceof Error ? e.message : "Activity unavailable"))
      .finally(() => setLoaded(true));
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  useVisibleInterval(refresh, 10000, open || pollActivity);

  useEffect(() => {
    if (!open) return;
    const onClick = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const unreadLines = lines.filter(
    (l) => (l.level === "info" || l.level === "ok") && typeof l.id === "number" && l.id > seenId,
  );
  const unread = activeRuns.length + unreadLines.length;

  const openPanel = () => {
    const next = !open;
    setOpen(next);
    if (next) {
      refresh();
      const maxId = lines.reduce((m, l) => (typeof l.id === "number" ? Math.max(m, l.id) : m), seenId);
      markNotifsSeen(maxId);
      setSeenOverride(maxId);
    }
  };

  const empty = !activeRuns.length && lines.length === 0;

  return (
    <div className="relative" ref={ref}>
      <button
        ref={buttonRef}
        type="button"
        onClick={openPanel}
        className={NAV_ICON_BUTTON}
        aria-label={unread > 0 ? `Notifications, ${unread} new` : "Notifications"}
        title="Notifications"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
      >
        <Bell className="h-4 w-4" />
        {unread > 0 ? (
          <span aria-hidden className="absolute right-1.5 top-1.5 flex h-2 w-2">
            {activeRuns.length ? (
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-amber-400 opacity-60" />
            ) : null}
            <span className="relative inline-flex h-2 w-2 rounded-full bg-amber-500 ring-2 ring-white dark:ring-slate-900" />
          </span>
        ) : null}
      </button>

      {open ? (
        <div
          id={panelId}
          role="dialog"
          aria-label="Notifications"
          className={cn(
            "absolute right-0 top-full z-[60] mt-2 w-[min(360px,calc(100vw-1.5rem))] overflow-hidden rounded-2xl border shadow-xl backdrop-blur-xl",
            "border-slate-200/80 bg-white/95 shadow-slate-900/10",
            "dark:border-white/10 dark:bg-slate-900/95 dark:shadow-black/50",
          )}
        >
          <div className="flex items-start justify-between gap-3 border-b border-slate-200/70 px-4 py-3 dark:border-white/10">
            <div className="min-w-0">
              <p className="text-sm font-semibold text-heading">Notifications</p>
              <p className="mt-0.5 text-[11px] text-muted">
                {pollActivity
                  ? "Live updates are on."
                  : "Live updates are off. Turn them on from Jobs or Settings."}
              </p>
            </div>
          </div>
          <ul className="max-h-[340px] space-y-0.5 overflow-y-auto p-1.5">
            {activeRuns.map((run) => (
              <li key={run.jobId} className="rounded-xl bg-amber-500/[0.08] px-3 py-2.5">
                <div className="flex items-start gap-2.5">
                  <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin text-amber-600 dark:text-amber-400" aria-hidden />
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-xs font-medium text-heading">
                      {pipelineStageLabel(run)} · {run.company ?? "Role"}
                    </p>
                    <Link
                      href={`/?job=${run.jobId}&step=${run.step}`}
                      onClick={() => setOpen(false)}
                      className="mt-0.5 inline-block rounded text-[11px] font-medium text-sky-700 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-sky-300"
                    >
                      Open role
                    </Link>
                  </div>
                </div>
              </li>
            ))}
            {lines.map((line) => (
              <li key={line.id} className="flex gap-2.5 rounded-xl px-3 py-2 hover:bg-slate-500/[0.06]">
                <LineIcon level={line.level} />
                <div className="min-w-0 flex-1">
                  <p
                    className={cn(
                      "line-clamp-2 text-xs",
                      line.level === "err" ? "text-rose-700 dark:text-rose-300" : "text-body",
                    )}
                    title={line.message}
                  >
                    {line.message}
                  </p>
                  <p className="mt-0.5 text-[11px] tabular-nums text-muted">{line.ago}</p>
                </div>
              </li>
            ))}
            {empty && !loaded ? (
              <li aria-hidden className="space-y-3 px-3 py-3">
                {[0, 1, 2].map((i) => (
                  <div key={i} className="flex gap-2.5">
                    <Skeleton className="h-3.5 w-3.5 shrink-0 rounded-full" />
                    <div className="flex-1 space-y-1.5">
                      <Skeleton className="h-3 w-4/5" />
                      <Skeleton className="h-2.5 w-16" />
                    </div>
                  </div>
                ))}
              </li>
            ) : null}
            {empty && loaded ? (
              <li>
                {loadError ? (
                  <EmptyState
                    className="py-8"
                    icon={<CircleAlert className="h-4 w-4" />}
                    title="Couldn't load activity"
                    description={loadError}
                    action={
                      <Button size="sm" icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={refresh}>
                        Retry
                      </Button>
                    }
                  />
                ) : (
                  <EmptyState
                    className="py-8"
                    icon={<Bell className="h-4 w-4" />}
                    title="No recent activity"
                    description="Pipeline runs, Scout results and inbox updates show up here."
                  />
                )}
              </li>
            ) : null}
          </ul>
          <div className="border-t border-slate-200/70 px-4 py-2.5 dark:border-white/10">
            <Link
              href="/activity"
              onClick={() => setOpen(false)}
              className="rounded text-[11px] font-medium text-sky-700 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-sky-300"
            >
              View all activity
            </Link>
          </div>
        </div>
      ) : null}
    </div>
  );
}
