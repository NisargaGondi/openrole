"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Building2, Search, X } from "lucide-react";
import { Select } from "@/components/signal/FilterControls";
import { Badge, Button, EmptyState, IconButton, Skeleton } from "@/components/signal/ui";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

type Target = {
  id: string;
  name: string;
  domain: string | null;
  tier: string | null;
  group?: string | null;
  priority?: number | null;
  has_ats: boolean;
  last_scouted_at?: string | null;
  last_tavily_scouted_at?: string | null;
  /** Set by the company radar when a board's roles keep failing Qualify (shown when the API sends it). */
  scout_paused_until?: string | null;
  scout_paused_reason?: string | null;
};

type SortKey = "group" | "name" | "recent";

/** Groups in Scout's rotation order (startups first, then Fortune, then extras). */
const GROUPS: { id: string; label: string; hint: string }[] = [
  { id: "forbes_30u30", label: "Forbes 30 Under 30", hint: "Startups from the Forbes 30 Under 30 list" },
  { id: "ai_focus", label: "AI-focused", hint: "Companies building AI products" },
  { id: "startup", label: "Startups", hint: "Other startups on your list" },
  { id: "radar", label: "Found automatically", hint: "Added by Scout from new postings, funding news and strong matches" },
  { id: "fortune", label: "Fortune 500", hint: "Large employers that hire engineers" },
  { id: "extra", label: "Extras", hint: "Other companies on your list" },
  { id: "other", label: "Other job boards", hint: "Companies whose job board Scout already knows" },
];

const SORT_OPTIONS = [
  { value: "group", label: "Group", hint: "In the order Scout checks them" },
  { value: "name", label: "Name", hint: "A to Z" },
  { value: "recent", label: "Last checked", hint: "Most recent first" },
];

/** A request stuck behind other connections should not look like an empty list. */
const SLOW_AFTER_MS = 10_000;

function groupId(t: Target): string {
  const id = (t.group || t.tier || "").toLowerCase();
  if (id === "promoted") return "radar";
  return id || "other";
}

function groupLabel(id: string): string {
  const known = GROUPS.find((g) => g.id === id);
  if (known) return known.label;
  const words = id.replace(/[_-]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : "Other";
}

function lastChecked(t: Target): number {
  const times = [t.last_scouted_at, t.last_tavily_scouted_at]
    .map((v) => (v ? Date.parse(v) : NaN))
    .filter((v) => Number.isFinite(v));
  return times.length ? Math.max(...times) : 0;
}

function pausedUntil(t: Target): number | null {
  if (!t.scout_paused_until) return null;
  const until = Date.parse(t.scout_paused_until);
  return Number.isFinite(until) && until > Date.now() ? until : null;
}

function timeAgo(ms: number): string {
  const diff = Date.now() - ms;
  const min = Math.round(diff / 60_000);
  if (min < 1) return "just now";
  if (min < 60) return `${min}m ago`;
  const hours = Math.round(min / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days}d ago`;
  return new Date(ms).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function formatDay(ms: number): string {
  return new Date(ms).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function TargetRow({ target }: { target: Target }) {
  const checked = lastChecked(target);
  const paused = pausedUntil(target);
  const promoted = (target.tier || "").toLowerCase() === "promoted";
  const detail = [
    target.domain,
    promoted ? "added after a strong match" : null,
    checked ? `checked ${timeAgo(checked)}` : "not checked yet",
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <li className="flex items-center gap-2 rounded-lg px-2 py-1.5 transition-colors hover:bg-slate-500/[0.06] dark:hover:bg-white/[0.04]">
      <div className="min-w-0 flex-1">
        <p className="truncate text-xs font-medium text-heading" title={target.name}>
          {target.name}
        </p>
        <p className="truncate text-[11px] text-muted" title={detail}>
          {detail}
        </p>
      </div>
      {paused ? (
        <Badge
          tone="warn"
          title={`Paused until ${formatDay(paused)}${target.scout_paused_reason ? `: ${target.scout_paused_reason}` : ""}`}
        >
          Paused
        </Badge>
      ) : null}
      <Badge
        tone={target.has_ats ? "info" : "neutral"}
        title={
          target.has_ats
            ? "Scout reads this company's job board directly"
            : "No job board on file, so Scout finds roles with web search"
        }
      >
        {target.has_ats ? "Job board" : "Web search"}
      </Badge>
    </li>
  );
}

export function ScoutTargetsPanel({ refreshKey = 0 }: { refreshKey?: number }) {
  const [targets, setTargets] = useState<Target[] | null>(null);
  const [count, setCount] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [slow, setSlow] = useState(false);
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<SortKey>("group");
  const [pausedOnly, setPausedOnly] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);
  const requestRef = useRef(0);

  const load = useCallback(() => {
    const id = ++requestRef.current;
    setError(null);
    setSlow(false);
    const timer = window.setTimeout(() => {
      if (requestRef.current === id) setSlow(true);
    }, SLOW_AFTER_MS);
    api
      .scoutTargets()
      .then((r) => {
        // Any successful answer is current data, even from an earlier attempt.
        setTargets(r.targets);
        setCount(r.count ?? r.targets.length);
        setError(null);
        setSlow(false);
      })
      .catch((e: unknown) => {
        if (requestRef.current !== id) return;
        setError(e instanceof Error ? e.message : "Could not load target companies.");
        setSlow(false);
      })
      .finally(() => window.clearTimeout(timer));
  }, []);

  useEffect(() => {
    // Deferred so the fetch never sets state synchronously inside the effect.
    queueMicrotask(load);
  }, [load, refreshKey]);

  const pausedCount = useMemo(
    () => (targets ?? []).filter((t) => pausedUntil(t) !== null).length,
    [targets],
  );

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    let rows = targets ?? [];
    if (pausedOnly) rows = rows.filter((t) => pausedUntil(t) !== null);
    if (q) {
      rows = rows.filter((t) =>
        `${t.name} ${t.domain ?? ""} ${groupLabel(groupId(t))}`.toLowerCase().includes(q),
      );
    }
    const byName = (a: Target, b: Target) => a.name.localeCompare(b.name);
    return sort === "recent"
      ? [...rows].sort((a, b) => lastChecked(b) - lastChecked(a) || byName(a, b))
      : [...rows].sort(byName);
  }, [targets, query, sort, pausedOnly]);

  const sections = useMemo(() => {
    if (sort !== "group") return null;
    const order = GROUPS.map((g) => g.id);
    const map = new Map<string, Target[]>();
    for (const t of visible) {
      const id = groupId(t);
      map.set(id, [...(map.get(id) ?? []), t]);
    }
    return [...map.entries()].sort(([a], [b]) => {
      const ia = order.indexOf(a);
      const ib = order.indexOf(b);
      return (ia === -1 ? order.length - 1 : ia) - (ib === -1 ? order.length - 1 : ib);
    });
  }, [visible, sort]);

  const loading = targets === null && !error;
  const filtered = Boolean(query.trim()) || pausedOnly;

  return (
    <div className="glass flex h-full min-h-0 flex-col overflow-hidden rounded-2xl">
      <div className="flex shrink-0 items-center gap-2 px-4 pb-2 pt-3">
        <Building2 className="h-4 w-4 shrink-0 text-sky-600 dark:text-sky-400" aria-hidden />
        <h3 className="text-sm font-semibold text-heading">Target companies</h3>
        {targets ? (
          <Badge tone="neutral" className="tabular-nums" title={`${count} companies in the rotation`}>
            {count.toLocaleString()}
          </Badge>
        ) : loading ? (
          <Skeleton className="h-4 w-8 rounded-full" />
        ) : null}
        {pausedCount > 0 ? (
          <button
            type="button"
            aria-pressed={pausedOnly}
            onClick={() => setPausedOnly((v) => !v)}
            className={cn(
              "ml-auto inline-flex h-7 items-center rounded-full px-2.5 text-[11px] font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-sky-500/40",
              pausedOnly
                ? "bg-amber-500/15 text-amber-800 dark:text-amber-200"
                : "text-muted hover:bg-slate-500/10 hover:text-heading",
            )}
            title="Boards Scout paused because their roles kept scoring low"
          >
            {pausedCount} paused
          </button>
        ) : null}
      </div>

      {targets && targets.length > 0 ? (
        <div className="flex shrink-0 items-center gap-1.5 px-3 pb-2">
          <div className="relative min-w-0 flex-1">
            <Search
              className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
              aria-hidden
            />
            <input
              ref={searchRef}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search"
              aria-label="Search target companies"
              className="glass-input h-8 w-full rounded-lg pl-8 pr-8 text-xs text-heading placeholder:text-slate-400"
            />
            {query ? (
              <IconButton
                label="Clear search"
                icon={<X className="h-3.5 w-3.5" />}
                className="absolute right-0.5 top-1/2 -translate-y-1/2"
                onClick={() => {
                  setQuery("");
                  searchRef.current?.focus();
                }}
              />
            ) : null}
          </div>
          <Select
            label="Sort companies"
            value={sort}
            onChange={(v) => setSort(v as SortKey)}
            options={SORT_OPTIONS}
            align="right"
            menuWidth={200}
            className="w-[7rem] shrink-0"
          />
        </div>
      ) : null}

      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        {loading ? (
          <div className="space-y-2.5 px-2 py-1" aria-busy="true" aria-label="Loading target companies">
            {Array.from({ length: 6 }, (_, i) => (
              <div key={i} className="flex items-center gap-2">
                <div className="min-w-0 flex-1 space-y-1.5">
                  <Skeleton className="h-3 w-2/5" />
                  <Skeleton className="h-2.5 w-3/5" />
                </div>
                <Skeleton className="h-5 w-16 rounded-full" />
              </div>
            ))}
            {slow ? (
              <div className="flex items-center justify-between gap-2 pt-1">
                <p className="text-[11px] text-muted">This is taking longer than usual.</p>
                <Button size="sm" variant="ghost" onClick={load}>
                  Try again
                </Button>
              </div>
            ) : null}
          </div>
        ) : error && !targets ? (
          <div className="flex flex-col items-center gap-2 px-4 py-8 text-center">
            <AlertCircle className="h-4 w-4 text-rose-500" aria-hidden />
            <p className="text-xs font-medium text-heading">Couldn’t load target companies</p>
            <p className="max-w-xs text-[11px] text-muted" title={error}>
              Check that the API is running, then try again.
            </p>
            <Button size="sm" onClick={load}>
              Retry
            </Button>
          </div>
        ) : targets && targets.length === 0 ? (
          <EmptyState
            icon={<Building2 className="h-4 w-4" />}
            title="No target companies yet"
            description="Scout adds companies here as it finds their job boards."
            className="py-8"
          />
        ) : visible.length === 0 ? (
          <EmptyState
            title={pausedOnly && !query.trim() ? "No paused boards" : "No matching companies"}
            description="Try a different name or clear the filter."
            action={
              filtered ? (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setQuery("");
                    setPausedOnly(false);
                  }}
                >
                  Clear filters
                </Button>
              ) : null
            }
            className="py-8"
          />
        ) : sections ? (
          sections.map(([id, rows]) => (
            <section key={id} className="pb-1">
              <h4
                className="sticky top-0 z-10 flex items-center justify-between gap-2 bg-white/80 px-2 pb-1 pt-2 text-[11px] font-semibold text-muted backdrop-blur-sm dark:bg-slate-900/80"
                title={GROUPS.find((g) => g.id === id)?.hint}
              >
                <span className="truncate">{groupLabel(id)}</span>
                <span className="tabular-nums font-medium">{rows.length}</span>
              </h4>
              <ul>
                {rows.map((t) => (
                  <TargetRow key={t.id} target={t} />
                ))}
              </ul>
            </section>
          ))
        ) : (
          <ul className="pt-1">
            {visible.map((t) => (
              <TargetRow key={t.id} target={t} />
            ))}
          </ul>
        )}
      </div>

      {targets && targets.length > 0 ? (
        <p
          className="shrink-0 truncate border-t glass-divider px-4 py-1.5 text-[11px] text-muted"
          title="Each Scout run checks a few boards that weren’t checked recently, new ones and startups first. Job sites fill the rest of the run."
        >
          Each Scout run checks a few of these.
        </p>
      ) : null}
    </div>
  );
}
