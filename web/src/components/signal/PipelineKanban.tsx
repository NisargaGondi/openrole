"use client";

import { useCallback, useMemo, useState, type Dispatch, type SetStateAction } from "react";
import Link from "next/link";
import {
  closestCorners,
  DndContext,
  DragOverlay,
  PointerSensor,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragStartEvent,
} from "@dnd-kit/core";
import { CSS } from "@dnd-kit/utilities";
import { GripVertical, Search, X } from "lucide-react";
import { CompanyLogo } from "@/components/signal/CompanyLogo";
import { api } from "@/lib/api";
import {
  filterJobsByKanbanQuery,
  groupJobsByKanbanColumn,
  jobKanbanColumn,
  KANBAN_COLUMNS,
  KANBAN_PREVIEW_LIMIT,
  type KanbanColumnId,
} from "@/lib/kanban";
import type { Job } from "@/lib/types";
import { cn } from "@/lib/utils";

type PipelineKanbanProps = {
  jobs: Job[];
  onJobsChange: Dispatch<SetStateAction<Job[]>>;
  /** Fill parent height (Analytics split layout). */
  fillHeight?: boolean;
};

function resolveDropColumn(overId: string, jobs: Job[]): KanbanColumnId | null {
  if (KANBAN_COLUMNS.some((c) => c.id === overId)) {
    return overId as KanbanColumnId;
  }
  const targetJob = jobs.find((j) => j.id === overId);
  if (targetJob) {
    return jobKanbanColumn(targetJob);
  }
  return null;
}

function KanbanJobCard({
  job,
  dragging,
  overlay,
  compact,
  dragHandleRef,
  dragHandleProps,
}: {
  job: Job;
  dragging?: boolean;
  overlay?: boolean;
  compact?: boolean;
  dragHandleRef?: (element: HTMLElement | null) => void;
  dragHandleProps?: Record<string, unknown>;
}) {
  return (
    <div
      className={cn(
        "rounded-lg border border-slate-200/80 bg-white shadow-sm dark:border-slate-700 dark:bg-slate-900",
        compact ? "p-2" : "p-3",
        dragging && "opacity-40",
        overlay && "rotate-1 shadow-lg ring-2 ring-sky-400/40",
      )}
    >
      <div className="flex items-start gap-1.5">
        <CompanyLogo
          company={job.company}
          size={compact ? 22 : 28}
          className="mt-0.5 shrink-0 rounded-md"
        />
        <div className="min-w-0 flex-1">
          <p className="truncate text-[10px] font-bold text-slate-800 dark:text-slate-100">{job.company}</p>
          <p className="line-clamp-2 text-[10px] font-medium leading-snug text-slate-600 dark:text-slate-300">
            {job.title}
          </p>
        </div>
        {!overlay ? (
          <button
            type="button"
            ref={dragHandleRef}
            {...dragHandleProps}
            className="shrink-0 rounded p-0.5 text-slate-300 hover:bg-slate-100 hover:text-slate-500 dark:hover:bg-slate-800 dark:hover:text-slate-400"
            aria-label={`Drag ${job.company} ${job.title}`}
          >
            <GripVertical className="h-3.5 w-3.5" aria-hidden />
          </button>
        ) : null}
      </div>
      {!compact ? (
        <Link
          href={`/jobs?job=${job.id}`}
          className="mt-1.5 inline-block text-[10px] font-semibold text-sky-600 hover:underline dark:text-sky-400"
        >
          Open in Jobs
        </Link>
      ) : null}
    </div>
  );
}

function DraggableJobCard({
  job,
  activeId,
  compact,
}: {
  job: Job;
  activeId: string | null;
  compact?: boolean;
}) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, isDragging } = useDraggable({
    id: job.id,
    data: { job, column: jobKanbanColumn(job) },
  });

  const style = transform
    ? { transform: CSS.Translate.toString(transform) }
    : undefined;

  return (
    <div ref={setNodeRef} style={style} className="touch-none">
      <KanbanJobCard
        job={job}
        compact={compact}
        dragging={isDragging || activeId === job.id}
        dragHandleRef={setActivatorNodeRef}
        dragHandleProps={{ ...listeners, ...attributes }}
      />
    </div>
  );
}

function KanbanColumn({
  columnId,
  label,
  hint,
  color,
  jobs,
  totalCount,
  hiddenCount,
  searching,
  activeId,
  fillHeight,
  compact,
}: {
  columnId: KanbanColumnId;
  label: string;
  hint: string;
  color: string;
  jobs: Job[];
  totalCount: number;
  hiddenCount: number;
  searching: boolean;
  activeId: string | null;
  fillHeight?: boolean;
  compact?: boolean;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: columnId });

  return (
    <div
      ref={setNodeRef}
      className={cn(
        "flex w-[11.5rem] shrink-0 flex-col rounded-xl border border-slate-200/80 bg-slate-50/70 dark:border-slate-700/80 dark:bg-slate-950/40",
        fillHeight ? "h-full min-h-0" : "min-h-[320px]",
        isOver && "ring-2 ring-sky-400/50",
      )}
    >
      <div className={cn("shrink-0 border-b border-slate-200/70 dark:border-slate-700/70", compact ? "px-2 py-2" : "px-3 py-3")}>
        <div className="flex items-center gap-1.5">
          <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ backgroundColor: color }} />
          <p className="truncate text-[10px] font-bold text-slate-800 dark:text-slate-100">{label}</p>
          <span className="ml-auto rounded-full bg-white px-1 py-0.5 text-[9px] font-bold text-slate-500 ring-1 ring-slate-200 dark:bg-slate-900 dark:ring-slate-700">
            {totalCount}
          </span>
        </div>
        {!compact ? <p className="mt-0.5 text-[9px] text-slate-500">{hint}</p> : null}
      </div>
      <div className="flex min-h-0 flex-1 flex-col gap-1.5 overflow-y-auto p-1.5">
        {jobs.length === 0 ? (
          <p className="px-1 py-4 text-center text-[9px] text-slate-400">
            {searching ? "No matches" : "Drop here"}
          </p>
        ) : (
          jobs.map((job) => (
            <DraggableJobCard key={job.id} job={job} activeId={activeId} compact={compact} />
          ))
        )}
        {hiddenCount > 0 ? (
          <p className="px-1 py-0.5 text-center text-[9px] font-medium text-slate-400">
            +{hiddenCount} · search
          </p>
        ) : null}
      </div>
    </div>
  );
}

export function PipelineKanban({ jobs, onJobsChange, fillHeight = false }: PipelineKanbanProps) {
  const [activeJob, setActiveJob] = useState<Job | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  const sensors = useSensors(
    useSensor(PointerSensor, {
      activationConstraint: { distance: 6 },
    }),
  );

  const visibleJobs = useMemo(() => jobs.filter((j) => j.status !== "archived"), [jobs]);
  const searchedJobs = useMemo(
    () => filterJobsByKanbanQuery(visibleJobs, query),
    [visibleJobs, query],
  );
  const groupedAll = useMemo(() => groupJobsByKanbanColumn(visibleJobs), [visibleJobs]);
  const groupedDisplay = useMemo(() => groupJobsByKanbanColumn(searchedJobs), [searchedJobs]);

  const searching = query.trim().length > 0;

  const applyLocalMove = useCallback((jobId: string, column: KanbanColumnId) => {
    onJobsChange((prev) =>
      prev.map((j) => (j.id === jobId ? { ...j, kanban_column: column } : j)),
    );
  }, [onJobsChange]);

  const onDragStart = (event: DragStartEvent) => {
    const job = event.active.data.current?.job as Job | undefined;
    setActiveJob(job ?? null);
  };

  const onDragEnd = async (event: DragEndEvent) => {
    setActiveJob(null);
    const jobId = String(event.active.id);
    const fromColumn = event.active.data.current?.column as KanbanColumnId | undefined;
    const overId = event.over?.id;
    if (!overId) return;

    const toColumn = resolveDropColumn(String(overId), visibleJobs);
    if (!toColumn) return;
    if (fromColumn === toColumn) return;

    const job = visibleJobs.find((j) => j.id === jobId);
    if (!job) return;

    applyLocalMove(jobId, toColumn);
    setPending(jobId);
    try {
      const res = await api.updateJobKanbanColumn(jobId, toColumn);
      onJobsChange((prev) => prev.map((j) => (j.id === jobId ? { ...j, ...res.job } : j)));
    } catch {
      onJobsChange((prev) => prev.map((j) => (j.id === jobId ? job : j)));
    } finally {
      setPending(null);
    }
  };

  return (
    <div className={cn("flex flex-col", fillHeight ? "min-h-0 flex-1 gap-2" : "space-y-3")}>
      <div className={cn("shrink-0", fillHeight && "flex items-center gap-2")}>
        {!fillHeight ? (
          <label className="mb-1 block text-[10px] font-bold uppercase tracking-wide text-slate-500">
            Find a role
          </label>
        ) : null}
        <div className={cn("relative", fillHeight ? "max-w-xs flex-1" : "max-w-md")}>
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Company or title…"
            className={cn(
              "glass-input w-full rounded-lg pl-8 pr-8 text-slate-800 dark:text-slate-100",
              fillHeight ? "py-1.5 text-xs" : "rounded-xl py-2.5 pl-10 pr-10 text-sm",
            )}
          />
          {query ? (
            <button
              type="button"
              onClick={() => setQuery("")}
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded-md p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-800"
              aria-label="Clear search"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          ) : null}
        </div>
        {fillHeight ? (
          <p className="hidden shrink-0 text-[10px] text-slate-500 sm:block">
            {searching
              ? `${searchedJobs.length} match${searchedJobs.length === 1 ? "" : "es"}`
              : `${KANBAN_PREVIEW_LIMIT}/col · search for more`}
          </p>
        ) : searching ? (
          <p className="mt-1.5 text-[11px] text-slate-500">
            Showing {searchedJobs.length} match{searchedJobs.length === 1 ? "" : "es"}
          </p>
        ) : (
          <p className="mt-1.5 text-[11px] text-slate-500">
            Previewing up to {KANBAN_PREVIEW_LIMIT} roles per column — search to find any role.
          </p>
        )}
      </div>

      <DndContext
        sensors={sensors}
        collisionDetection={closestCorners}
        onDragStart={onDragStart}
        onDragEnd={onDragEnd}
      >
        <div className={cn("min-h-0", fillHeight ? "flex-1 overflow-x-auto overflow-y-hidden" : "overflow-x-auto pb-2")}>
          <div className={cn("flex min-w-max gap-2", fillHeight && "h-full")}>
            {KANBAN_COLUMNS.map((col) => {
              const total = groupedAll[col.id].length;
              const columnJobs = groupedDisplay[col.id];
              const displayJobs = searching
                ? columnJobs
                : columnJobs.slice(0, KANBAN_PREVIEW_LIMIT);
              const hiddenCount = searching ? 0 : Math.max(0, total - KANBAN_PREVIEW_LIMIT);

              return (
                <KanbanColumn
                  key={col.id}
                  columnId={col.id}
                  label={col.label}
                  hint={col.hint}
                  color={col.color}
                  jobs={displayJobs}
                  totalCount={total}
                  hiddenCount={hiddenCount}
                  searching={searching}
                  activeId={pending ?? (activeJob?.id ?? null)}
                  fillHeight={fillHeight}
                  compact={fillHeight}
                />
              );
            })}
          </div>
        </div>
        <DragOverlay dropAnimation={null}>
          {activeJob ? <KanbanJobCard job={activeJob} overlay compact={fillHeight} /> : null}
        </DragOverlay>
      </DndContext>

      {!fillHeight && visibleJobs.length === 0 ? (
        <p className="text-sm text-muted">Scout or ingest a role to populate the board.</p>
      ) : null}
    </div>
  );
}
