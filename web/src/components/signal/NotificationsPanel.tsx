"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Bell, Check, Circle, Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { usePipelineRun } from "@/components/signal/PipelineRunProvider";
import { pipelineStageLabel } from "@/lib/pipelineRun";
import { loadLiveUpdatePrefs, loadNotifSeenId, markNotifsSeen } from "@/lib/uiPrefs";
import type { ActivityLine } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useVisibleInterval } from "@/lib/useVisibleInterval";

export function NotificationsPanel() {
  const [open, setOpen] = useState(false);
  const [lines, setLines] = useState<ActivityLine[]>([]);
  const [seenId, setSeenId] = useState(0);
  const [pollActivity, setPollActivity] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const { activeRuns } = usePipelineRun();

  const refresh = useCallback(() => {
    api
      .activity()
      .then((a) => {
        setLines(a.lines.slice(-8).reverse());
        setLoadError(null);
      })
      .catch((e) => setLoadError(e instanceof Error ? e.message : "Activity unavailable"));
  }, []);

  useEffect(() => {
    setSeenId(loadNotifSeenId());
    setPollActivity(loadLiveUpdatePrefs().pollActivity);
    refresh();
  }, [refresh]);

  useVisibleInterval(refresh, 10000, open || pollActivity);

  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, []);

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
      setSeenId(maxId);
    }
  };

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={openPanel}
        className="relative rounded-full p-2 text-slate-400 transition hover:bg-indigo-50 hover:text-indigo-600 dark:hover:bg-slate-800"
        aria-label="Notifications"
      >
        <Bell className="h-5 w-5" />
        {unread > 0 && (
          <span className="absolute right-1.5 top-1.5 flex h-2 w-2">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-orange-400 opacity-75" />
            <span className="relative inline-flex h-2 w-2 rounded-full bg-orange-500" />
          </span>
        )}
      </button>

      {open && (
        <div className="glass-float absolute right-0 top-full z-[60] mt-2 w-[min(360px,calc(100vw-2rem))] overflow-hidden rounded-2xl shadow-xl">
          <div className="border-b border-indigo-100/80 px-4 py-3 dark:border-indigo-500/20">
            <p className="text-sm font-bold text-slate-900 dark:text-white">Notifications</p>
            <p className="mt-0.5 text-[10px] text-slate-500">
              Live polling is {pollActivity ? "on" : "off"} — change under Jobs → Live updates or Settings.
            </p>
          </div>
          <ul className="max-h-[320px] overflow-y-auto p-2">
            {activeRuns.map((run) => (
              <li key={run.jobId} className="mb-1 rounded-xl bg-orange-50 px-3 py-2.5 dark:bg-orange-950/40">
                <div className="flex items-center gap-2">
                  <Loader2 className="h-4 w-4 animate-spin text-orange-500" />
                  <div>
                    <p className="text-xs font-bold text-orange-700 dark:text-orange-300">
                      {pipelineStageLabel(run)} · {run.company ?? "Role"}
                    </p>
                    <Link
                      href={`/?job=${run.jobId}&step=${run.step}`}
                      onClick={() => setOpen(false)}
                      className="text-[10px] font-semibold text-indigo-600 hover:underline"
                    >
                      Open role →
                    </Link>
                  </div>
                </div>
              </li>
            ))}
            {lines.map((line) => (
              <li key={line.id} className="flex gap-2 rounded-xl px-3 py-2 hover:bg-indigo-50/80 dark:hover:bg-indigo-950/30">
                {line.level === "ok" ? (
                  <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-500" />
                ) : (
                  <Circle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-indigo-400" />
                )}
                <div>
                  <p className={cn("text-xs", line.level === "err" && "text-red-600")}>{line.message}</p>
                  <p className="text-[10px] text-slate-400">{line.ago}</p>
                </div>
              </li>
            ))}
            {!activeRuns.length && lines.length === 0 && (
              <li className="px-3 py-6 text-center text-xs text-slate-500">
                {loadError ? `Could not load activity: ${loadError}` : "No recent activity"}
              </li>
            )}
          </ul>
          <div className="border-t border-indigo-100/80 px-4 py-2 dark:border-indigo-500/20">
            <Link
              href="/activity"
              onClick={() => setOpen(false)}
              className="text-[11px] font-semibold text-indigo-600 hover:underline"
            >
              View all activity →
            </Link>
          </div>
        </div>
      )}
    </div>
  );
}
