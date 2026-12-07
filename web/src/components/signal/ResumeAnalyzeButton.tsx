"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown, Loader2, Play, RefreshCw } from "lucide-react";
import { StageRunButton } from "@/components/signal/StageRunButton";
import {
  getCachedResumeOptions,
  prefetchResumeOptions,
  type ResumeOption,
} from "@/lib/resumeOptions";
import { cn } from "@/lib/utils";

type Props = {
  jobId: string;
  done: boolean;
  company?: string | null;
  role?: string | null;
  sourceUrl?: string | null;
  onLog: (msg: string) => void;
  onRefresh: () => void;
  /** Icon trigger + dropdown (stage chips / summaries). */
  compact?: boolean;
  className?: string;
};

function useResumeOptions() {
  const [options, setOptions] = useState<ResumeOption[]>(() => getCachedResumeOptions() ?? []);
  const [selected, setSelected] = useState<string[]>(() => {
    const cached = getCachedResumeOptions();
    if (!cached?.length) return [];
    const pipeline = cached.filter((o) => o.pipeline_default).map((o) => o.label);
    return pipeline.length ? pipeline : cached.map((o) => o.label);
  });
  // "All" only when every configured resume is in the default set.
  const [selectAll, setSelectAll] = useState(() => {
    const cached = getCachedResumeOptions();
    if (!cached?.length) return false;
    const pipeline = cached.filter((o) => o.pipeline_default);
    return pipeline.length === 0 || pipeline.length === cached.length;
  });
  const [loaded, setLoaded] = useState(() => getCachedResumeOptions() != null);

  useEffect(() => {
    let cancelled = false;
    void prefetchResumeOptions().then((opts) => {
      if (cancelled) return;
      setOptions(opts);
      setLoaded(true);
      const pipeline = opts.filter((o) => o.pipeline_default).map((o) => o.label);
      const initial = pipeline.length ? pipeline : opts.map((o) => o.label);
      setSelected((prev) => {
        if (!prev.length) return initial;
        // Migrate from the old single-ML default when pipeline defaults are available.
        if (prev.length === 1 && pipeline.length > 1) return initial;
        return prev;
      });
      setSelectAll(!pipeline.length || pipeline.length === opts.length);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const toggle = (label: string) => {
    setSelectAll(false);
    setSelected((prev) =>
      prev.includes(label) ? prev.filter((l) => l !== label) : [...prev, label],
    );
  };

  const toggleAll = () => {
    const next = !selectAll;
    setSelectAll(next);
    setSelected(next ? options.map((o) => o.label) : []);
    if (!next) {
      const def = options.find((x) => x.is_default) ?? options[0];
      if (def) setSelected([def.label]);
    }
  };

  const resumeLabels: string[] =
    !options.length
      ? ["__all__"]
      : selectAll || (selected.length > 0 && selected.length === options.length)
        ? ["__all__"]
        : selected.length
          ? selected
          : (() => {
              const def = options.find((x) => x.is_default) ?? options[0];
              return def ? [def.label] : ["__all__"];
            })();

  const summary =
    !loaded
      ? "Loading…"
      : !options.length
        ? "No resumes configured"
        : selectAll || selected.length === options.length
          ? `All (${options.length})`
          : selected.length === 1
            ? selected[0]
            : `${selected.length} selected`;

  return {
    options,
    selected,
    selectAll,
    loaded,
    toggle,
    toggleAll,
    resumeLabels,
    summary,
    canRun: loaded && (options.length === 0 || selectAll || selected.length > 0),
  };
}

function PickerList({
  options,
  selected,
  selectAll,
  onToggle,
  onToggleAll,
}: {
  options: ResumeOption[];
  selected: string[];
  selectAll: boolean;
  onToggle: (label: string) => void;
  onToggleAll: () => void;
}) {
  if (!options.length) {
    return (
      <p className="px-1 text-[10px] text-slate-500">
        No resumes in Settings / <code className="text-[9px]">CANDIDATE_RESUME_PATHS</code>
      </p>
    );
  }
  return (
    <div className="flex max-h-40 flex-col gap-1 overflow-y-auto">
      <label className="flex cursor-pointer items-center gap-2 rounded-lg px-1 py-0.5 text-[11px] font-semibold hover:bg-indigo-50 dark:hover:bg-indigo-950/40">
        <input type="checkbox" checked={selectAll} onChange={onToggleAll} />
        All resumes ({options.length})
      </label>
      {options.map((r) => (
        <label
          key={r.label}
          className="flex cursor-pointer items-center gap-2 rounded-lg px-1 py-0.5 text-[11px] hover:bg-indigo-50 dark:hover:bg-indigo-950/40"
        >
          <input
            type="checkbox"
            checked={selectAll || selected.includes(r.label)}
            disabled={selectAll}
            onChange={() => onToggle(r.label)}
          />
          <span className="min-w-0 truncate">{r.label}</span>
          {r.pipeline_default ? (
            <span className="text-[9px] text-indigo-500">pipeline</span>
          ) : r.is_default ? (
            <span className="text-[9px] text-slate-400">scout default</span>
          ) : null}
        </label>
      ))}
    </div>
  );
}

/** Run / re-run resume analysis with an explicit resume picker. */
export function ResumeAnalyzeButton({
  jobId,
  done,
  company,
  role,
  sourceUrl,
  onLog,
  onRefresh,
  compact = false,
  className,
}: Props) {
  const picker = useResumeOptions();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: Event) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [open]);

  if (compact) {
    return (
      <div ref={rootRef} className={cn("relative", className)} onClick={(e) => e.stopPropagation()}>
        <button
          type="button"
          title={`Analyze resume · ${picker.summary}`}
          aria-label="Choose resume and analyze"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className="inline-flex h-5 items-center gap-0.5 rounded-full border border-indigo-200 bg-white px-1 text-indigo-600 transition hover:bg-indigo-50 dark:border-indigo-500/40 dark:bg-slate-900"
        >
          {/* Never spin for resume-list fetch — only StageRunButton spins while a run is active. */}
          {done ? (
            <RefreshCw className="h-2.5 w-2.5" />
          ) : (
            <Play className="h-2.5 w-2.5 fill-current" />
          )}
          <ChevronDown className="h-2.5 w-2.5 opacity-60" />
        </button>
        {open ? (
          <div className="absolute right-0 z-50 mt-1 w-56 rounded-xl border border-indigo-100 bg-white p-2 shadow-lg dark:border-indigo-500/30 dark:bg-slate-900">
            <p className="mb-1.5 px-1 text-[9px] font-bold uppercase tracking-wide text-slate-500">
              Resume(s) to analyze
            </p>
            {!picker.loaded ? (
              <p className="flex items-center gap-1.5 px-1 py-2 text-[10px] text-slate-500">
                <Loader2 className="h-3 w-3 animate-spin" /> Loading resumes…
              </p>
            ) : (
              <PickerList
                options={picker.options}
                selected={picker.selected}
                selectAll={picker.selectAll}
                onToggle={picker.toggle}
                onToggleAll={picker.toggleAll}
              />
            )}
            <div className="mt-2 border-t border-indigo-50 pt-2 dark:border-indigo-500/20">
              <StageRunButton
                jobId={jobId}
                step="apply"
                done={done}
                company={company}
                role={role}
                sourceUrl={sourceUrl}
                resumeLabels={picker.resumeLabels}
                onLog={(m) => {
                  onLog(m);
                  if (
                    m.toLowerCase().includes("done") ||
                    m.toLowerCase().includes("ready") ||
                    m.toLowerCase().includes("analysis")
                  ) {
                    setOpen(false);
                  }
                }}
                onRefresh={() => {
                  onRefresh();
                  setOpen(false);
                }}
                className="w-full justify-center"
              />
            </div>
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <div className={cn("flex flex-col items-stretch gap-1.5 sm:items-end", className)}>
      <label className="flex min-w-[12rem] flex-col gap-1">
        <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
          Resume(s)
        </span>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="flex items-center justify-between gap-2 rounded-xl border border-indigo-100 bg-white px-3 py-2 text-left text-xs font-semibold text-slate-800 dark:border-indigo-500/30 dark:bg-slate-900 dark:text-white"
        >
          <span className="min-w-0 truncate">{picker.summary}</span>
          <ChevronDown className={cn("h-3.5 w-3.5 shrink-0 opacity-60", open && "rotate-180")} />
        </button>
      </label>
      {open ? (
        <div className="w-full min-w-[14rem] rounded-xl border border-indigo-100 bg-white p-2 shadow-sm dark:border-indigo-500/30 dark:bg-slate-900">
          <PickerList
            options={picker.options}
            selected={picker.selected}
            selectAll={picker.selectAll}
            onToggle={picker.toggle}
            onToggleAll={picker.toggleAll}
          />
        </div>
      ) : null}
      <StageRunButton
        jobId={jobId}
        step="apply"
        done={done}
        company={company}
        role={role}
        sourceUrl={sourceUrl}
        resumeLabels={picker.resumeLabels}
        onLog={onLog}
        onRefresh={onRefresh}
      />
    </div>
  );
}
