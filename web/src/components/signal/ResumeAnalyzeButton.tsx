"use client";

import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Check, ChevronDown, Play, RefreshCw } from "lucide-react";
import { StageRunButton } from "@/components/signal/StageRunButton";
import { Skeleton } from "@/components/signal/ui";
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
        ? "None yet"
        : selectAll || selected.length === options.length
          ? `All ${options.length}`
          : selected.length === 1
            ? selected[0]
            : `${selected.length} of ${options.length}`;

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

type Picker = ReturnType<typeof useResumeOptions>;

const MENU_CLASS = cn(
  "absolute right-0 top-full z-50 mt-1.5 w-64 rounded-xl border p-1 text-left shadow-xl backdrop-blur-xl",
  "border-slate-200/80 bg-white/95 shadow-slate-900/10",
  "dark:border-white/10 dark:bg-slate-900/95 dark:shadow-black/50",
);

function CheckRow({
  checked,
  disabled,
  onClick,
  label,
  hint,
  strong,
}: {
  checked: boolean;
  disabled?: boolean;
  onClick: () => void;
  label: string;
  hint?: string;
  strong?: boolean;
}) {
  return (
    <button
      type="button"
      role="menuitemcheckbox"
      aria-checked={checked}
      disabled={disabled}
      onClick={onClick}
      title={label}
      className={cn(
        "flex h-8 w-full items-center gap-2 rounded-lg px-2 text-left text-xs outline-none transition-colors",
        "hover:bg-slate-100/80 focus-visible:bg-slate-100 dark:hover:bg-white/5 dark:focus-visible:bg-white/[0.07]",
        "disabled:cursor-not-allowed disabled:opacity-60",
        strong ? "font-medium text-slate-900 dark:text-white" : "text-slate-600 dark:text-slate-300",
      )}
    >
      <span
        className={cn(
          "flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded border",
          checked ? "border-sky-500 bg-sky-500 text-white" : "border-slate-300 dark:border-white/20",
        )}
      >
        {checked ? <Check className="h-2.5 w-2.5" strokeWidth={3} /> : null}
      </span>
      <span className="min-w-0 flex-1 truncate">{label}</span>
      {hint ? <span className="shrink-0 text-[11px] text-slate-400 dark:text-slate-500">{hint}</span> : null}
    </button>
  );
}

function PickerMenu({ picker }: { picker: Picker }) {
  if (!picker.loaded) {
    return (
      <div className="space-y-1.5 px-2 py-1.5" aria-busy>
        <Skeleton className="h-5 w-full" />
        <Skeleton className="h-5 w-4/5" />
        <Skeleton className="h-5 w-3/5" />
      </div>
    );
  }
  if (!picker.options.length) {
    return <p className="px-2 py-2 text-xs text-muted">No resumes yet. Add them in Settings.</p>;
  }
  return (
    <>
      <CheckRow
        strong
        checked={picker.selectAll}
        onClick={picker.toggleAll}
        label="All resumes"
        hint={String(picker.options.length)}
      />
      <div className="my-1 border-t border-slate-200/70 dark:border-white/10" />
      <div className="max-h-56 overflow-y-auto">
        {picker.options.map((r) => (
          <CheckRow
            key={r.label}
            checked={picker.selectAll || picker.selected.includes(r.label)}
            disabled={picker.selectAll}
            onClick={() => picker.toggle(r.label)}
            label={r.label}
            hint={r.pipeline_default ? "Pipeline" : r.is_default ? "Scout default" : undefined}
          />
        ))}
      </div>
    </>
  );
}

function onMenuKeyDown(e: KeyboardEvent<HTMLDivElement>) {
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  const items = Array.from(
    e.currentTarget.querySelectorAll<HTMLElement>('[role="menuitemcheckbox"]:not([disabled])'),
  );
  if (!items.length) return;
  e.preventDefault();
  const i = items.indexOf(document.activeElement as HTMLElement);
  const next = e.key === "ArrowDown" ? (i + 1) % items.length : (i - 1 + items.length) % items.length;
  items[next]?.focus();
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
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: Event) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const menuHeader = <p className="px-2 pb-1 pt-1.5 text-[11px] font-medium text-muted">Resumes to analyze</p>;

  if (compact) {
    return (
      <div ref={rootRef} className={cn("relative", className)} onClick={(e) => e.stopPropagation()}>
        <button
          ref={triggerRef}
          type="button"
          title={`Analyze resumes: ${picker.summary}`}
          aria-label="Choose resumes and analyze"
          aria-haspopup="menu"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className="inline-flex h-5 items-center gap-0.5 rounded-full border border-indigo-200 bg-white px-1 text-indigo-600 outline-none transition hover:bg-indigo-50 focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:border-indigo-500/40 dark:bg-slate-900"
        >
          {/* Never spin for resume-list fetch — only StageRunButton spins while a run is active. */}
          {done ? <RefreshCw className="h-2.5 w-2.5" /> : <Play className="h-2.5 w-2.5 fill-current" />}
          <ChevronDown className="h-2.5 w-2.5 opacity-60" />
        </button>
        {open ? (
          <div role="menu" aria-label="Resumes to analyze" className={MENU_CLASS} onKeyDown={onMenuKeyDown}>
            {menuHeader}
            <PickerMenu picker={picker} />
            <div className="mt-1 border-t border-slate-200/70 px-1 pb-1 pt-2 dark:border-white/10">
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
    <div className={cn("flex flex-wrap items-center justify-end gap-2", className)}>
      <div ref={rootRef} className="relative min-w-0">
        <button
          ref={triggerRef}
          type="button"
          aria-haspopup="menu"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          title={picker.summary}
          className={cn(
            "inline-flex h-8 min-w-[11rem] max-w-[16rem] items-center gap-1.5 rounded-lg border px-2.5 text-xs outline-none transition-colors",
            "border-slate-200/80 bg-white/50 text-slate-700 hover:border-slate-300 focus-visible:ring-2 focus-visible:ring-sky-500/40",
            "dark:border-white/10 dark:bg-white/[0.03] dark:text-slate-200 dark:hover:border-white/20",
          )}
        >
          <span className="shrink-0 text-slate-500 dark:text-slate-400">Resumes</span>
          <span className="min-w-0 flex-1 truncate text-left font-medium">{picker.summary}</span>
          <ChevronDown className={cn("h-3.5 w-3.5 shrink-0 opacity-60 transition-transform", open && "rotate-180")} />
        </button>
        {open ? (
          <div role="menu" aria-label="Resumes to analyze" className={MENU_CLASS} onKeyDown={onMenuKeyDown}>
            {menuHeader}
            <PickerMenu picker={picker} />
          </div>
        ) : null}
      </div>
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
        className="h-8 rounded-lg px-3 text-xs"
      />
    </div>
  );
}
