"use client";

import { useCallback, useMemo, useRef, useState, type Dispatch, type SetStateAction } from "react";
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
import { IconButton } from "@/components/signal/ui";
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

/** Narrowest a column gets before the board scrolls sideways. */
const COLUMN_MIN_REM = 9;
const COLUMN_GAP_REM = 0.5;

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
  const company = job.company || "Unknown company";
  return (
    <div
      className={cn(
        "group/card rounded-lg border border-slate-200/70 bg-white/85 shadow-sm transition-shadow hover:shadow dark:border-white/10 dark:bg-slate-900/70",
        compact ? "p-2" : "p-2.5",
        dragging && "opacity-40",
        overlay && "rotate-1 shadow-lg ring-2 ring-sky-400/40",
      )}
    >
      <div className="flex items-center gap-1.5">
        <CompanyLogo company={job.company} size={compact ? 18 : 22} className="shrink-0 rounded-md" />
        <p className="min-w-0 flex-1 truncate text-[11px] font-semibold text-heading" title={company}>
          {company}
        </p>
        {!overlay ? (
          <button
            type="button"
            ref={dragHandleRef}
            {...dragHandleProps}
            aria-label={`Move ${company}, ${job.title}, to another stage`}
            title="Drag to another stage"
            className="-mr-1 inline-flex h-7 w-6 shrink-0 cursor-grab items-center justify-center rounded-md text-slate-400 opacity-60 outline-none transition hover:bg-slate-500/10 hover:text-slate-600 focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-sky-500/40 active:cursor-grabbing group-hover/card:opacity-100 dark:hover:text-slate-300"
          >
            <GripVertical className="h-3.5 w-3.5" aria-hidden />
          </button>
        ) : null}
      </div>
      {overlay ? (
        <p className="mt-1 line-clamp-2 text-[11px] leading-snug text-body">{job.title}</p>
      ) : (
        <Link
          href={`/jobs?job=${job.id}`}
          title={`${job.title}, open in Jobs`}
          className="mt-1 line-clamp-2 rounded text-[11px] leading-snug text-body outline-none hover:text-sky-700 hover:underline focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:hover:text-sky-300"
        >
          {job.title}
        </Link>
      )}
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
  dragging,
  activeId,
  fillHeight,
  compact,
  onShowMore,
}: {
  columnId: KanbanColumnId;
  label: string;
  hint: string;
  color: string;
  jobs: Job[];
  totalCount: number;
  hiddenCount: number;
  searching: boolean;
  dragging: boolean;
  activeId: string | null;
  fillHeight?: boolean;
  compact?: boolean;
  onShowMore: () => void;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: columnId });
  const emptyText = searching
    ? "No matches"
    : dragging
      ? "Drop here"
      : columnId === "archived"
        ? "Drag a role here to archive it"
        : "No roles yet";

  return (
    <div
      ref={setNodeRef}
      role="group"
      aria-label={`${label}: ${totalCount} role${totalCount === 1 ? "" : "s"}`}
      className={cn(
        "flex flex-col rounded-xl bg-slate-500/[0.06] transition-colors dark:bg-white/[0.03]",
        fillHeight ? "h-full min-h-0 min-w-0 flex-1 basis-0" : "min-h-[320px] w-[11.5rem] shrink-0",
        isOver && "bg-sky-500/10 ring-2 ring-sky-400/50 dark:bg-sky-400/10",
      )}
    >
      <header className="flex shrink-0 items-center gap-1.5 px-2.5 pb-1.5 pt-2.5" title={hint}>
        <span className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: color }} aria-hidden />
        <h3 className="min-w-0 flex-1 truncate text-xs font-semibold text-heading">{label}</h3>
        <span className="shrink-0 text-[11px] font-medium tabular-nums text-muted">
          {totalCount.toLocaleString()}
        </span>
      </header>
      {!compact ? <p className="-mt-1 px-2.5 pb-1.5 text-[11px] text-muted">{hint}</p> : null}
      <div className="flex min-h-0 flex-1 flex-col gap-1.5 overflow-y-auto px-1.5 pb-1.5">
        {jobs.length === 0 ? (
          <div
            className={cn(
              "flex items-center justify-center rounded-lg px-2 text-center text-[11px] transition-colors",
              dragging
                ? "min-h-[5rem] flex-1 border border-dashed border-sky-400/50 text-sky-700 dark:text-sky-300"
                : "py-5 text-muted",
            )}
          >
            {emptyText}
          </div>
        ) : (
          jobs.map((job) => (
            <DraggableJobCard key={job.id} job={job} activeId={activeId} compact={compact} />
          ))
        )}
        {hiddenCount > 0 ? (
          <button
            type="button"
            onClick={onShowMore}
            title="Search to find any role in this stage"
            className="h-7 shrink-0 rounded-lg text-[11px] font-medium tabular-nums text-muted outline-none transition-colors hover:bg-slate-500/10 hover:text-heading focus-visible:ring-2 focus-visible:ring-sky-500/40"
          >
            {hiddenCount.toLocaleString()} more
          </button>
        ) : null}
      </div>
    </div>
  );
}

export function PipelineKanban({ jobs, onJobsChange, fillHeight = false }: PipelineKanbanProps) {
  const [activeJob, setActiveJob] = useState<Job | null>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);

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

  const focusSearch = () => {
    searchRef.current?.focus();
    searchRef.current?.scrollIntoView({ block: "nearest" });
  };

  const columnCount = KANBAN_COLUMNS.length;
  const boardMinWidth = `calc(${columnCount} * ${COLUMN_MIN_REM}rem + ${columnCount - 1} * ${COLUMN_GAP_REM}rem)`;

  return (
    <div className={cn("flex flex-col gap-2", fillHeight && "min-h-0 flex-1")}>
      <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1.5">
        <div className="relative w-full max-w-xs">
          <Search
            className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
            aria-hidden
          />
          <input
            ref={searchRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search company, title or location"
            aria-label="Search roles on the board"
            className="glass-input h-8 w-full rounded-lg pl-8 pr-8 text-xs text-heading outline-none placeholder:text-slate-400"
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
        <p className="text-[11px] text-muted" aria-live="polite">
          {searching
            ? `${searchedJobs.length.toLocaleString()} match${searchedJobs.length === 1 ? "" : "es"}`
            : `Showing the ${KANBAN_PREVIEW_LIMIT} newest roles in each stage. Search to find any role.`}
        </p>
      </div>

      <DndContext
        sensors={sensors}
        collisionDetection={closestCorners}
        onDragStart={onDragStart}
        onDragEnd={onDragEnd}
      >
        <div
          className={cn(
            "min-h-0 overflow-x-auto",
            fillHeight ? "flex-1 overflow-y-hidden pb-1" : "pb-2",
          )}
        >
          <div
            className={cn("flex", fillHeight ? "h-full" : "min-w-max")}
            style={{ gap: `${COLUMN_GAP_REM}rem`, minWidth: fillHeight ? boardMinWidth : undefined }}
          >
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
                  dragging={activeJob !== null}
                  activeId={pending ?? (activeJob?.id ?? null)}
                  fillHeight={fillHeight}
                  compact={fillHeight}
                  onShowMore={focusSearch}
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
        <p className="text-sm text-muted">Scout or add a role to fill the board.</p>
      ) : null}
    </div>
  );
}
