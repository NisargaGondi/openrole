"use client";

import { useEffect, useId, useMemo, useRef, useState, useSyncExternalStore } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowDown, ArrowUp, CornerDownLeft, Radar, RefreshCw, Search, SearchX, X } from "lucide-react";
import { api } from "@/lib/api";
import { saveSession } from "@/lib/session";
import type { Job } from "@/lib/types";
import { deriveVisaTags, type VisaTagVariant } from "@/lib/visa";
import { cn } from "@/lib/utils";
import { CompanyLogo } from "@/components/signal/CompanyLogo";
import { Badge, Button, EmptyState, IconButton, Skeleton } from "@/components/signal/ui";

type Props = {
  open: boolean;
  onClose: () => void;
};

const VISA_TONE: Record<VisaTagVariant, "success" | "info" | "warn" | "danger"> = {
  opt: "success",
  cpt: "success",
  stem: "success",
  sponsor: "info",
  unknown: "warn",
  no_sponsor: "danger",
};

const noopSubscribe = () => () => {};

/** True on Apple platforms (for the ⌘ / Ctrl hint). Server render assumes Mac. */
export function useIsMac(): boolean {
  return useSyncExternalStore(
    noopSubscribe,
    () => /Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent),
    () => true,
  );
}

function Kbd({ children, label }: { children: React.ReactNode; label?: string }) {
  return (
    <kbd
      aria-label={label}
      className="inline-flex h-5 min-w-5 items-center justify-center rounded-md border border-slate-200/80 bg-white/70 px-1 font-sans text-[10px] font-semibold text-slate-500 dark:border-white/10 dark:bg-white/[0.06]"
    >
      {children}
    </kbd>
  );
}

const jobHref = (id: string) => `/jobs?job=${id}&view=role`;

/** Quick find over saved roles (Cmd/Ctrl+K): arrows move, Enter opens, Esc closes. */
export function SearchPalette({ open, onClose }: Props) {
  const router = useRouter();
  const isMac = useIsMac();
  const listId = useId();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    const previousFocus = document.activeElement;
    inputRef.current?.focus();
    api
      .jobs()
      .then(({ jobs: rows }) => {
        if (alive) {
          setJobs(rows);
          setLoadError(null);
        }
      })
      .catch((e) => {
        if (alive) setLoadError(e instanceof Error ? e.message : "Search unavailable");
      });
    return () => {
      alive = false;
      if (previousFocus instanceof HTMLElement) previousFocus.focus();
    };
  }, [open, attempt]);

  const results = useMemo(() => {
    if (!jobs) return [];
    const q = query.trim().toLowerCase();
    if (!q) return jobs.slice(0, 8);
    return jobs
      .filter((j) => `${j.title} ${j.company} ${j.locations?.join(" ")}`.toLowerCase().includes(q))
      .slice(0, 12);
  }, [jobs, query]);

  const activeIndex = results.length ? Math.min(active, results.length - 1) : -1;

  useEffect(() => {
    if (activeIndex < 0) return;
    listRef.current
      ?.querySelector<HTMLElement>(`[data-index="${activeIndex}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [activeIndex]);

  if (!open) return null;

  const openJob = (job: Job) => {
    saveSession({ jobId: job.id, step: "qualify" });
    onClose();
  };

  const optionId = (i: number) => `${listId}-option-${i}`;

  return (
    <div
      className="fixed inset-0 z-[100] flex items-start justify-center bg-slate-950/40 p-3 pt-[min(12dvh,6rem)] sm:px-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Find a saved role"
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            onClose();
            return;
          }
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            if (!results.length) return;
            event.preventDefault();
            const step = event.key === "ArrowDown" ? 1 : -1;
            setActive((activeIndex + step + results.length) % results.length);
            return;
          }
          if (event.key === "Enter" && event.target === inputRef.current && activeIndex >= 0) {
            event.preventDefault();
            const job = results[activeIndex];
            openJob(job);
            router.push(jobHref(job.id));
            return;
          }
          if (event.key !== "Tab") return;
          const controls = event.currentTarget.querySelectorAll<HTMLElement>("input:not([disabled]), button:not([disabled]), a[href]:not([tabindex='-1'])");
          const first = controls[0];
          const last = controls[controls.length - 1];
          if (event.shiftKey && document.activeElement === first) {
            event.preventDefault();
            last?.focus();
          }
          if (!event.shiftKey && document.activeElement === last) {
            event.preventDefault();
            first?.focus();
          }
        }}
        className={cn(
          "flex max-h-full w-full max-w-xl flex-col overflow-hidden rounded-2xl border shadow-2xl backdrop-blur-xl",
          "border-slate-200/80 bg-white/95 shadow-slate-900/15",
          "dark:border-white/10 dark:bg-slate-900/95 dark:shadow-black/50",
        )}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex shrink-0 items-center gap-2.5 border-b border-slate-200/70 px-4 py-2.5 dark:border-white/10">
          <Search className="h-4 w-4 shrink-0 text-slate-400" aria-hidden />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActive(0);
            }}
            role="combobox"
            aria-expanded={results.length > 0}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={activeIndex >= 0 ? optionId(activeIndex) : undefined}
            aria-label="Search roles, companies or locations"
            placeholder="Search roles, companies, locations…"
            className="h-8 min-w-0 flex-1 bg-transparent text-sm text-heading outline-none placeholder:text-slate-400"
          />
          <span className="hidden sm:inline-flex">
            <Kbd>Esc</Kbd>
          </span>
          <IconButton label="Close search" icon={<X className="h-4 w-4" />} onClick={onClose} />
        </div>

        <ul ref={listRef} id={listId} role="listbox" aria-label="Saved roles" className="min-h-0 max-h-[360px] overflow-y-auto overscroll-contain p-1.5">
          {loadError ? (
            <li role="presentation">
              <EmptyState
                icon={<SearchX className="h-4 w-4" />}
                title="Couldn't load your saved roles"
                description={loadError}
                action={
                  <Button
                    size="sm"
                    icon={<RefreshCw className="h-3.5 w-3.5" />}
                    onClick={() => {
                      setLoadError(null);
                      setAttempt((n) => n + 1);
                    }}
                  >
                    Retry
                  </Button>
                }
              />
            </li>
          ) : !jobs ? (
            Array.from({ length: 5 }, (_, i) => (
              <li key={i} role="presentation" aria-hidden className="flex items-center gap-3 px-2.5 py-2">
                <Skeleton className="h-8 w-8 shrink-0 rounded-lg" />
                <div className="min-w-0 flex-1 space-y-1.5">
                  <Skeleton className="h-3.5 w-3/5" />
                  <Skeleton className="h-3 w-2/5" />
                </div>
              </li>
            ))
          ) : results.length === 0 ? (
            <li role="presentation">
              <EmptyState
                icon={<SearchX className="h-4 w-4" />}
                title={query.trim() ? `No saved roles match “${query.trim()}”` : "No saved roles yet"}
                description={query.trim() ? "Try a company, a title or a city." : "Roles you save from Scout show up here."}
                action={
                  <Link
                    href="/scout"
                    onClick={onClose}
                    className="inline-flex h-7 items-center gap-1 rounded-lg px-2.5 text-[11px] font-semibold text-sky-700 outline-none hover:bg-sky-500/10 focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-sky-300"
                  >
                    <Radar className="h-3.5 w-3.5" aria-hidden />
                    Find roles on Scout
                  </Link>
                }
              />
            </li>
          ) : (
            results.map((j, i) => {
              const location = j.locations?.[0] ?? "Location unspecified";
              const tags = deriveVisaTags(j.visa);
              return (
                <li key={j.id} role="presentation">
                  <Link
                    id={optionId(i)}
                    role="option"
                    aria-selected={i === activeIndex}
                    data-index={i}
                    href={jobHref(j.id)}
                    tabIndex={-1}
                    onMouseMove={() => i !== activeIndex && setActive(i)}
                    onClick={() => openJob(j)}
                    className={cn(
                      "flex items-center gap-3 rounded-xl px-2.5 py-2 outline-none transition-colors",
                      i === activeIndex ? "bg-slate-100/90 dark:bg-white/[0.07]" : "",
                    )}
                  >
                    <CompanyLogo
                      domain={j.company_domain}
                      company={j.company}
                      size={32}
                      className="rounded-lg shadow-none"
                    />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium text-heading" title={j.title}>
                        {j.title}
                      </p>
                      <p className="truncate text-xs text-muted" title={`${j.company ?? ""} · ${location}`}>
                        {j.company} · {location}
                      </p>
                    </div>
                    {tags.length ? (
                      <div className="hidden shrink-0 items-center gap-1 sm:flex">
                        {tags.slice(0, 2).map((t) => (
                          <Badge key={t.id} tone={VISA_TONE[t.variant]} title={t.title}>
                            {t.label}
                          </Badge>
                        ))}
                      </div>
                    ) : null}
                  </Link>
                </li>
              );
            })
          )}
        </ul>

        <div className="flex shrink-0 items-center justify-between gap-3 border-t border-slate-200/70 px-4 py-2 text-[11px] text-muted dark:border-white/10">
          <span className="hidden items-center gap-3 sm:flex">
            <span className="inline-flex items-center gap-1">
              <Kbd label="Up arrow">
                <ArrowUp className="h-3 w-3" />
              </Kbd>
              <Kbd label="Down arrow">
                <ArrowDown className="h-3 w-3" />
              </Kbd>
              to move
            </span>
            <span className="inline-flex items-center gap-1">
              <Kbd label="Enter">
                <CornerDownLeft className="h-3 w-3" />
              </Kbd>
              to open
            </span>
            <span className="inline-flex items-center gap-1">
              <Kbd>{isMac ? "⌘K" : "Ctrl K"}</Kbd>
              to toggle
            </span>
          </span>
          <Link
            href="/scout"
            onClick={onClose}
            className="rounded font-medium text-sky-700 outline-none hover:underline focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-sky-300"
          >
            Find new roles on Scout
          </Link>
        </div>
      </div>
    </div>
  );
}
