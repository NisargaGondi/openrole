"use client";

import Link from "next/link";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { ChevronUp, GripVertical, Loader2, X } from "lucide-react";
import { Badge, Button, IconButton } from "@/components/signal/ui";
import { api } from "@/lib/api";
import {
  clearPipelineRuns,
  loadPipelineRuns,
  pipelineRunLabel,
  pipelineStageLabel,
  savePipelineRuns,
  type PipelineRunState,
} from "@/lib/pipelineRun";
import { saveSession } from "@/lib/session";
import {
  clampPipelineChipPosition,
  defaultPipelineChipPosition,
  loadLiveUpdatePrefs,
  loadPipelineChipPosition,
  savePipelineChipPosition,
  type PipelineChipPosition,
} from "@/lib/uiPrefs";
import { useVisibleInterval } from "@/lib/useVisibleInterval";
import { cn } from "@/lib/utils";

type Ctx = {
  /** All in-flight runs (multiple jobs). */
  activeRuns: PipelineRunState[];
  /** Most recently started run (compat). Prefer runForJob / activeRuns. */
  activeRun: PipelineRunState | null;
  /** True if any tracked run is cancelling (compat). Prefer isCancelling(jobId). */
  cancelling: boolean;
  runForJob: (jobId: string) => PipelineRunState | null;
  isRunning: (jobId?: string) => boolean;
  isCancelling: (jobId: string) => boolean;
  startRun: (run: Omit<PipelineRunState, "startedAt" | "status">) => void;
  /** Finish one job's run. If omitted, clears all (avoid in multi-run flows). */
  finishRun: (jobId?: string) => void;
  markCancelling: (jobId: string) => void;
  requestCancel: (jobId: string) => Promise<boolean>;
};

const PipelineRunCtx = createContext<Ctx>({
  activeRuns: [],
  activeRun: null,
  cancelling: false,
  runForJob: () => null,
  isRunning: () => false,
  isCancelling: () => false,
  startRun: () => {},
  finishRun: () => {},
  markCancelling: () => {},
  requestCancel: async () => false,
});

function upsertRun(runs: PipelineRunState[], next: PipelineRunState): PipelineRunState[] {
  const rest = runs.filter((r) => r.jobId !== next.jobId);
  return [...rest, next];
}

function PipelineRunsChip({
  activeRuns,
  cancelError,
  requestCancel,
}: {
  activeRuns: PipelineRunState[];
  cancelError: string | null;
  requestCancel: (jobId: string) => Promise<boolean>;
}) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<PipelineChipPosition | null>(null);
  const [dragging, setDragging] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{ startX: number; startY: number; origX: number; origY: number } | null>(
    null,
  );
  const count = activeRuns.length;
  const cancellingCount = activeRuns.filter((r) => r.status === "cancelling").length;
  const preview =
    activeRuns
      .map((r) => {
        const who = pipelineRunLabel(r);
        const stage = pipelineStageLabel(r);
        return `${who} · ${stage}`;
      })
      .slice(0, 2)
      .join("; ") || "pipeline";

  const measureChip = useCallback(() => {
    const el = rootRef.current;
    const w = el?.offsetWidth ?? Math.min(640, window.innerWidth - 32);
    const h = el?.offsetHeight ?? 56;
    return { w, h };
  }, []);

  useLayoutEffect(() => {
    const saved = loadPipelineChipPosition();
    const { w, h } = measureChip();
    if (saved) {
      setPos(clampPipelineChipPosition(saved, w, h));
    } else {
      setPos(defaultPipelineChipPosition(w, h));
    }
  }, [measureChip]);

  useEffect(() => {
    const onResize = () => {
      setPos((prev) => {
        if (!prev) return prev;
        const { w, h } = measureChip();
        return clampPipelineChipPosition(prev, w, h);
      });
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [measureChip]);

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  useEffect(() => {
    if (!count) setOpen(false);
  }, [count]);

  const panelAbove =
    pos == null || pos.y > (typeof window !== "undefined" ? window.innerHeight * 0.45 : 400);

  const onDragPointerDown = (e: React.PointerEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (!pos) return;
    dragRef.current = { startX: e.clientX, startY: e.clientY, origX: pos.x, origY: pos.y };
    setDragging(true);
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };

  const onDragPointerMove = (e: React.PointerEvent) => {
    if (!dragRef.current) return;
    const { w, h } = measureChip();
    const dx = e.clientX - dragRef.current.startX;
    const dy = e.clientY - dragRef.current.startY;
    setPos(
      clampPipelineChipPosition(
        { x: dragRef.current.origX + dx, y: dragRef.current.origY + dy },
        w,
        h,
      ),
    );
  };

  const onDragPointerUp = (e: React.PointerEvent) => {
    if (!dragRef.current) return;
    dragRef.current = null;
    setDragging(false);
    setPos((current) => {
      if (current) savePipelineChipPosition(current);
      return current;
    });
    (e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId);
  };

  if (!pos) return null;

  const chipBar = (
    <div
      className={cn(
        "flex overflow-hidden rounded-2xl border border-slate-200/80 bg-white/95 shadow-lg shadow-slate-900/10 backdrop-blur-xl",
        "dark:border-white/10 dark:bg-slate-900/95 dark:shadow-black/40",
        open && "ring-2 ring-sky-500/30",
        dragging && "cursor-grabbing",
      )}
    >
      <button
        type="button"
        aria-label="Drag to move pipeline chip"
        title="Drag to move"
        onPointerDown={onDragPointerDown}
        onPointerMove={onDragPointerMove}
        onPointerUp={onDragPointerUp}
        onPointerCancel={onDragPointerUp}
        className={cn(
          "flex shrink-0 touch-none items-center justify-center border-r border-slate-200/70 px-1.5 text-slate-400 outline-none",
          "hover:bg-slate-100/80 hover:text-slate-600 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-sky-500/40",
          "dark:border-white/10 dark:hover:bg-white/[0.06]",
          dragging ? "cursor-grabbing" : "cursor-grab",
        )}
      >
        <GripVertical className="h-4 w-4" />
      </button>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-label={`${count} pipeline${count === 1 ? "" : "s"} running`}
        title="Show running pipelines"
        className="flex min-w-0 flex-1 items-center gap-2.5 px-3 py-2 text-left outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-sky-500/40"
      >
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-sky-500/10 text-sky-600 dark:text-sky-300">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-semibold text-heading">
            {cancellingCount === count
              ? `Cancelling ${count}…`
              : `${count} pipeline${count === 1 ? "" : "s"} running`}
          </span>
          <span className="block truncate text-xs text-muted">
            {preview}
            {count > 2 ? ` and ${count - 2} more` : ""}
          </span>
        </span>
        <ChevronUp
          className={cn(
            "h-4 w-4 shrink-0 text-slate-400 transition-transform",
            open && "rotate-180",
          )}
        />
      </button>
    </div>
  );

  return (
    <div
      ref={rootRef}
      style={{ left: pos.x, top: pos.y }}
      className={cn(
        "pipeline-runs-chip fixed z-[80] w-[min(40rem,calc(100vw-2rem))]",
        dragging && "select-none",
      )}
    >
      <div className={cn("flex flex-col", !panelAbove && "flex-col-reverse")}>
        {open ? (
          <div
            className={cn(
              "max-h-[min(24rem,45vh)] overflow-y-auto rounded-2xl border border-slate-200/80 bg-white/95 shadow-xl shadow-slate-900/10 backdrop-blur-xl dark:border-white/10 dark:bg-slate-900/95 dark:shadow-black/40",
              panelAbove ? "mb-2" : "mt-2",
            )}
          >
          <div className="sticky top-0 flex items-center justify-between gap-2 border-b border-slate-200/70 bg-white/90 py-1.5 pl-3.5 pr-1.5 dark:border-white/10 dark:bg-slate-900/90">
            <p className="text-xs font-semibold text-heading">Running pipelines</p>
            <IconButton label="Close pipeline list" icon={<X className="h-3.5 w-3.5" />} onClick={() => setOpen(false)} />
          </div>
          {cancelError ? (
            <div
              role="alert"
              className="border-b border-rose-200/70 bg-rose-50 px-3.5 py-2 text-xs font-medium text-rose-700 dark:border-rose-500/25 dark:bg-rose-500/10 dark:text-rose-200"
            >
              {cancelError}
            </div>
          ) : null}
          <ul className="divide-y divide-slate-200/70 dark:divide-white/[0.06]">
            {activeRuns.map((run) => {
              const isCancel = run.status === "cancelling";
              const stage = pipelineStageLabel(run);
              return (
                <li key={run.jobId} className="flex items-start gap-3 px-3.5 py-2.5">
                  <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-sky-500/10 text-sky-600 dark:text-sky-300">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex min-w-0 items-center gap-2">
                      <p className="truncate text-sm font-semibold text-heading">{run.company ?? "Company"}</p>
                      <Badge tone={isCancel ? "danger" : "info"}>{stage}</Badge>
                    </div>
                    {run.role ? (
                      <p className="mt-0.5 truncate text-xs text-body" title={run.role}>
                        {run.role}
                      </p>
                    ) : null}
                    <p className="mt-0.5 truncate text-[11px] text-muted">
                      {run.step === "pipeline" && run.phase
                        ? "Full pipeline. Keeps running if you leave this page."
                        : "Keeps running if you leave this page."}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <Link
                      href={`/?job=${run.jobId}&step=${run.step}`}
                      onClick={() => {
                        saveSession({ jobId: run.jobId, step: run.step });
                        setOpen(false);
                      }}
                      className="inline-flex h-7 items-center rounded-lg border border-slate-200/80 bg-white/60 px-2.5 text-[11px] font-semibold text-slate-700 outline-none transition hover:border-slate-300 hover:bg-white/90 focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:border-white/10 dark:bg-white/[0.04] dark:text-slate-200 dark:hover:bg-white/[0.08]"
                    >
                      View
                    </Link>
                    {!isCancel ? (
                      <Button variant="danger" size="sm" onClick={() => void requestCancel(run.jobId)}>
                        Cancel
                      </Button>
                    ) : null}
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
        ) : null}
        {chipBar}
      </div>
    </div>
  );
}

export function PipelineRunProvider({ children }: { children: React.ReactNode }) {
  const [activeRuns, setActiveRuns] = useState<PipelineRunState[]>([]);
  const [showBanner, setShowBanner] = useState(true);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  const syncFromServer = useCallback(async () => {
    try {
      const { runs } = await api.pipelineStatus();
      if (runs.length) {
        const next = runs.map((r) => ({
          jobId: r.job_id,
          step: r.step,
          company: r.company ?? undefined,
          role: r.role ?? undefined,
          phase: r.phase ?? undefined,
          startedAt: r.started_at,
          status: (r.status === "cancelling" ? "cancelling" : "running") as
            | "running"
            | "cancelling",
        }));
        setActiveRuns(next);
        savePipelineRuns(next);
        return;
      }
      // Don't wipe freshly started local runs before the server has registered them.
      setActiveRuns((prev) => {
        const now = Date.now();
        const keep = prev.filter((r) => {
          const started = Date.parse(r.startedAt);
          if (!Number.isFinite(started)) return false;
          return now - started < 45_000;
        });
        if (keep.length) {
          savePipelineRuns(keep);
          return keep;
        }
        if (prev.length) clearPipelineRuns();
        return [];
      });
    } catch {
      /* API offline — keep sessionStorage state */
    }
  }, []);

  useEffect(() => {
    setShowBanner(loadLiveUpdatePrefs().showPipelineBanner);
    const stored = loadPipelineRuns();
    if (stored.length) setActiveRuns(stored);
    void syncFromServer();
  }, [syncFromServer]);

  useVisibleInterval(syncFromServer, activeRuns.length ? 2500 : 12000, true);

  const startRun = useCallback((run: Omit<PipelineRunState, "startedAt" | "status">) => {
    const next: PipelineRunState = {
      ...run,
      startedAt: new Date().toISOString(),
      status: "running",
    };
    setActiveRuns((prev) => {
      const merged = upsertRun(prev, next);
      savePipelineRuns(merged);
      return merged;
    });
  }, []);

  const finishRun = useCallback((jobId?: string) => {
    setActiveRuns((prev) => {
      const next = jobId ? prev.filter((r) => r.jobId !== jobId) : [];
      if (next.length) savePipelineRuns(next);
      else clearPipelineRuns();
      return next;
    });
  }, []);

  const markCancelling = useCallback((jobId: string) => {
    setActiveRuns((prev) => {
      const merged = prev.map((r) =>
        r.jobId === jobId ? { ...r, status: "cancelling" as const } : r,
      );
      savePipelineRuns(merged);
      return merged;
    });
  }, []);

  const requestCancel = useCallback(
    async (jobId: string) => {
      markCancelling(jobId);
      setCancelError(null);
      try {
        await api.cancelPipeline(jobId);
        return true;
      } catch {
        // Keep the run active — finishing here looked like a successful cancel.
        setActiveRuns((prev) => {
          const merged = prev.map((r) =>
            r.jobId === jobId && r.status === "cancelling"
              ? { ...r, status: "running" as const }
              : r,
          );
          savePipelineRuns(merged);
          return merged;
        });
        setCancelError("Couldn't cancel. The pipeline is still running, so try again in a moment.");
        return false;
      }
    },
    [markCancelling],
  );

  const runForJob = useCallback(
    (jobId: string) => activeRuns.find((r) => r.jobId === jobId) ?? null,
    [activeRuns],
  );

  const activeRun = activeRuns.length ? activeRuns[activeRuns.length - 1] : null;
  const cancelling = activeRuns.some((r) => r.status === "cancelling");

  const value = useMemo(
    () => ({
      activeRuns,
      activeRun,
      cancelling,
      runForJob,
      isRunning: (jobId?: string) =>
        jobId ? activeRuns.some((r) => r.jobId === jobId) : activeRuns.length > 0,
      isCancelling: (jobId: string) =>
        activeRuns.some((r) => r.jobId === jobId && r.status === "cancelling"),
      startRun,
      finishRun,
      markCancelling,
      requestCancel,
    }),
    [
      activeRuns,
      activeRun,
      cancelling,
      runForJob,
      startRun,
      finishRun,
      markCancelling,
      requestCancel,
    ],
  );

  return (
    <PipelineRunCtx.Provider value={value}>
      {mounted && showBanner && activeRuns.length > 0
        ? createPortal(
            <PipelineRunsChip
              activeRuns={activeRuns}
              cancelError={cancelError}
              requestCancel={requestCancel}
            />,
            document.body,
          )
        : null}
      {children}
    </PipelineRunCtx.Provider>
  );
}

export function usePipelineRun() {
  return useContext(PipelineRunCtx);
}
