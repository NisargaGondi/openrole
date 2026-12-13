"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, History } from "lucide-react";
import { Badge, Button, EmptyState, Skeleton } from "@/components/signal/ui";
import { api } from "@/lib/api";

type Run = Record<string, unknown>;

const TRIGGER_LABELS: Record<string, string> = {
  manual: "Manual run",
  daily: "Daily run",
  "radar-boards": "New boards check",
};

function num(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

function parseTime(value: unknown): number | null {
  if (typeof value !== "string" || !value) return null;
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : null;
}

function formatWhen(ms: number): string {
  const date = new Date(ms);
  const time = date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  const today = new Date();
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  if (date.toDateString() === today.toDateString()) return `Today, ${time}`;
  if (date.toDateString() === yesterday.toDateString()) return `Yesterday, ${time}`;
  return `${date.toLocaleDateString(undefined, { month: "short", day: "numeric" })}, ${time}`;
}

function formatDuration(ms: number): string {
  const minutes = Math.max(1, Math.round(ms / 60_000));
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? `${hours} h ${rest} min` : `${hours} h`;
}

function RunRow({ run }: { run: Run }) {
  const finished = parseTime(run.finished_at) ?? parseTime(run.logged_at);
  const started = parseTime(run.started_at);
  const ingested = num(run.ingested_new);
  const found = num(run.discovered ?? run.scanned);
  const checked = num(run.discovery_budget_used);
  const errors = Array.isArray(run.errors) ? run.errors.map(String) : [];
  const trigger = typeof run.trigger === "string" ? TRIGGER_LABELS[run.trigger] : undefined;
  const detail = [
    trigger,
    checked
      ? `${checked.toLocaleString()} checked of ${found.toLocaleString()} found`
      : `${found.toLocaleString()} found`,
    finished && started && finished > started ? formatDuration(finished - started) : null,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <li className="rounded-xl px-2.5 py-2 transition-colors hover:bg-slate-500/[0.06] dark:hover:bg-white/[0.04]">
      <div className="flex items-center gap-1.5">
        <p className="min-w-0 flex-1 truncate text-xs font-medium text-heading">
          {finished ? formatWhen(finished) : "Earlier run"}
        </p>
        {errors.length ? (
          <Badge tone="danger" title={errors.slice(0, 3).join("\n")}>
            {errors.length === 1 ? "1 error" : `${errors.length} errors`}
          </Badge>
        ) : null}
        <Badge tone={ingested > 0 ? "success" : "neutral"} className="tabular-nums">
          {ingested > 0 ? `${ingested.toLocaleString()} new` : "No new roles"}
        </Badge>
      </div>
      <p className="mt-0.5 truncate text-[11px] text-muted" title={detail}>
        {detail}
      </p>
    </li>
  );
}

export function ScoutHistoryPanel({ refreshKey = 0 }: { refreshKey?: number }) {
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const requestRef = useRef(0);

  const load = useCallback(() => {
    const id = ++requestRef.current;
    setError(null);
    api
      .scoutHistory()
      .then((r) => {
        if (requestRef.current === id) setRuns(r.runs.slice(0, 6));
      })
      .catch((e: unknown) => {
        if (requestRef.current === id) setError(e instanceof Error ? e.message : "Could not load runs.");
      });
  }, []);

  useEffect(() => {
    queueMicrotask(load);
  }, [load, refreshKey]);

  return (
    <div className="glass flex h-full min-h-0 flex-1 flex-col overflow-hidden rounded-2xl">
      <div className="flex shrink-0 items-center gap-2 px-4 pb-1.5 pt-3">
        <History className="h-4 w-4 shrink-0 text-sky-600 dark:text-sky-400" aria-hidden />
        <h3 className="text-sm font-semibold text-heading">Recent runs</h3>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-1.5 pb-2">
        {error && !runs ? (
          <div className="flex flex-col items-center gap-2 px-4 py-6 text-center">
            <AlertCircle className="h-4 w-4 text-rose-500" aria-hidden />
            <p className="text-xs font-medium text-heading" title={error}>
              Couldn’t load recent runs
            </p>
            <Button size="sm" onClick={load}>
              Retry
            </Button>
          </div>
        ) : runs === null ? (
          <div className="space-y-3 px-2.5 py-1.5" aria-busy="true" aria-label="Loading recent runs">
            {Array.from({ length: 3 }, (_, i) => (
              <div key={i} className="space-y-1.5">
                <div className="flex items-center gap-2">
                  <Skeleton className="h-3 flex-1" />
                  <Skeleton className="h-5 w-14 rounded-full" />
                </div>
                <Skeleton className="h-2.5 w-3/4" />
              </div>
            ))}
          </div>
        ) : runs.length === 0 ? (
          <EmptyState
            icon={<History className="h-4 w-4" />}
            title="No runs yet"
            description="Each Scout run shows up here with how many new roles it saved."
            className="py-6"
          />
        ) : (
          <ul className="space-y-0.5">
            {runs.map((run, i) => (
              <RunRow key={typeof run.run_id === "string" ? run.run_id : i} run={run} />
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
