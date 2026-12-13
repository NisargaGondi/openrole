"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import {
  Background,
  BaseEdge,
  type EdgeProps,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  getBezierPath,
  useNodesState,
  useReactFlow,
  type Edge,
  type Node,
  type NodeMouseHandler,
  type OnNodeDrag,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  BookOpen,
  Briefcase,
  Check,
  Copy,
  ExternalLink,
  Lock,
  LockOpen,
  Mail,
  Maximize,
  Maximize2,
  Minus,
  Plus,
  User,
  Users,
  X,
} from "lucide-react";
import { CompanyLogo } from "@/components/signal/CompanyLogo";
import { Badge, IconButton } from "@/components/signal/ui";
import {
  buildNetworkGraph,
  NODE_SIZE,
  type CompanyJobRef,
  type CompanyNodeData,
  type ContactNodeData,
  type JobNodeData,
  type MoreNodeData,
  type PlaceholderNodeData,
} from "@/lib/networkGraphLayout";
import type { Contact, Job, OutreachDraft, PipelineState } from "@/lib/types";
import { cn } from "@/lib/utils";

type Props = {
  job: Job;
  contacts: Contact[];
  drafts?: OutreachDraft[];
  companyJobs?: CompanyJobRef[];
  pipeline: PipelineState;
  activeStep?: string;
  cmuAlumniCount?: number;
  researchedCount?: number;
  compact?: boolean;
  embedded?: boolean;
  fillHeight?: boolean;
  /** Shown inside the empty graph, e.g. a "Find people" button. */
  emptyAction?: ReactNode;
};

/** Inline graph shows this many people at most; the expanded view shows everyone. */
const INLINE_MAX_CONTACTS = 10;

type HoverState =
  | { kind: "contact"; data: ContactNodeData }
  | { kind: "company"; data: CompanyNodeData }
  | { kind: "role"; data: JobNodeData }
  | null;

/** Node top-centre in viewport pixels; bottomOffset is the rendered node height. */
type TooltipAnchor = { x: number; y: number; bottomOffset?: number };

/** Lets custom nodes reach page-level UI (empty-state action, expand). */
const GraphUi = createContext<{ emptyAction?: ReactNode; emptyTitle: string; onExpand?: () => void }>({
  emptyTitle: "No contacts yet",
});

const HIDDEN_HANDLE = "!h-1 !w-1 !min-h-0 !min-w-0 !border-0 !bg-transparent";

function YouNode() {
  return (
    <div className="flex cursor-grab flex-col items-center gap-1 active:cursor-grabbing" style={{ width: NODE_SIZE.you.w }}>
      <Handle type="source" position={Position.Right} className={HIDDEN_HANDLE} style={{ top: 24 }} />
      <div className="flex h-12 w-12 items-center justify-center rounded-full border-2 border-sky-500 bg-white shadow-sm ring-4 ring-sky-500/10 dark:border-sky-400 dark:bg-slate-900">
        <User className="h-5 w-5 text-sky-600 dark:text-sky-300" aria-hidden />
      </div>
      <p className="text-[11px] font-semibold text-heading">You</p>
    </div>
  );
}

function CompanyNode({ data }: { data: CompanyNodeData }) {
  return (
    <div className="flex cursor-grab flex-col items-center gap-1 active:cursor-grabbing" style={{ width: NODE_SIZE.company.w }}>
      <Handle type="target" position={Position.Left} className={HIDDEN_HANDLE} style={{ top: 20 }} />
      <Handle type="source" position={Position.Right} className={HIDDEN_HANDLE} style={{ top: 20 }} />
      <CompanyLogo domain={data.domain} company={data.label} size={40} circular className="ring-2 ring-white dark:ring-slate-800" />
      <p className="max-w-full truncate text-[11px] font-semibold text-heading" title={data.label}>
        {data.label}
      </p>
    </div>
  );
}

function RoleNode({ data }: { data: JobNodeData }) {
  return (
    <div
      className="cursor-grab rounded-xl border border-sky-500/40 bg-white px-3 py-2 shadow-sm active:cursor-grabbing dark:border-sky-400/30 dark:bg-slate-900"
      style={{ width: NODE_SIZE.role.w, minHeight: NODE_SIZE.role.h }}
    >
      <Handle type="target" position={Position.Left} className={HIDDEN_HANDLE} />
      <Handle type="source" position={Position.Right} className={HIDDEN_HANDLE} />
      <div className="flex items-start gap-2">
        <Briefcase className="mt-0.5 h-3.5 w-3.5 shrink-0 text-sky-600 dark:text-sky-300" aria-hidden />
        <div className="min-w-0">
          <p className="line-clamp-2 text-xs font-semibold leading-snug text-heading">{data.title}</p>
          {data.status ? <p className="mt-0.5 text-[11px] text-muted">{data.status}</p> : null}
        </div>
      </div>
    </div>
  );
}

function ContactNode({ data }: { data: ContactNodeData }) {
  const c = data.contact;
  return (
    <div
      className={cn(
        "cursor-grab rounded-xl border bg-white px-2.5 py-1.5 shadow-sm transition-shadow hover:shadow-md active:cursor-grabbing dark:bg-slate-900",
        data.hasDraft
          ? "border-orange-400/70 dark:border-orange-400/50"
          : c.has_research
            ? "border-emerald-500/50 dark:border-emerald-400/40"
            : "border-slate-200 dark:border-white/10",
      )}
      style={{ width: NODE_SIZE.contact.w }}
    >
      <Handle type="target" position={Position.Left} className={HIDDEN_HANDLE} />
      <div className="flex items-center gap-1.5">
        <p className="min-w-0 flex-1 truncate text-xs font-semibold text-heading">{c.full_name}</p>
        {data.hasDraft ? (
          <Mail className="h-3 w-3 shrink-0 text-orange-500" aria-label="Draft written" />
        ) : c.has_research ? (
          <BookOpen className="h-3 w-3 shrink-0 text-emerald-600 dark:text-emerald-400" aria-label="Researched" />
        ) : null}
      </div>
      <p className="truncate text-[11px] text-muted">{c.title || "Contact"}</p>
    </div>
  );
}

function MoreNode({ data }: { data: MoreNodeData }) {
  const { onExpand } = useContext(GraphUi);
  return (
    <div style={{ width: NODE_SIZE.more.w }}>
      <Handle type="target" position={Position.Left} className={HIDDEN_HANDLE} />
      <button
        type="button"
        onClick={onExpand}
        className="nodrag nopan flex h-[46px] w-full items-center justify-center gap-1.5 rounded-xl border border-dashed border-slate-300 bg-white/70 text-xs font-medium text-body transition hover:border-sky-400 hover:text-heading dark:border-white/15 dark:bg-slate-900/60"
      >
        <Users className="h-3.5 w-3.5 text-muted" aria-hidden />
        {data.count} more
      </button>
    </div>
  );
}

function PlaceholderNode({ data }: { data: PlaceholderNodeData }) {
  const { emptyAction, emptyTitle } = useContext(GraphUi);
  return (
    <div
      className="flex flex-col items-center rounded-xl border border-dashed border-slate-300 bg-white/70 px-4 py-3 text-center dark:border-white/15 dark:bg-slate-900/60"
      style={{ width: NODE_SIZE.placeholder.w, minHeight: NODE_SIZE.placeholder.h }}
    >
      <Handle type="target" position={Position.Left} className={HIDDEN_HANDLE} />
      <span className="mb-1.5 flex h-8 w-8 items-center justify-center rounded-lg bg-slate-500/10 text-slate-400">
        <Users className="h-4 w-4" aria-hidden />
      </span>
      <p className="text-xs font-semibold text-heading">{emptyTitle}</p>
      <p className="mt-0.5 text-[11px] leading-snug text-muted">
        Recruiters, hiring managers and alumni at {data.company} show up here.
      </p>
      {emptyAction ? <div className="nodrag nopan mt-2.5">{emptyAction}</div> : null}
    </div>
  );
}

function PulseEdge({ id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, style, markerEnd, data }: EdgeProps) {
  const [path] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition });
  const active = data?.active as boolean;
  return (
    <>
      <BaseEdge id={id} path={path} style={style} markerEnd={markerEnd} />
      {active ? (
        <circle r="3" fill="#f97316">
          <animateMotion dur="2.4s" repeatCount="indefinite" path={path} />
        </circle>
      ) : null}
    </>
  );
}

const nodeTypes = {
  you: YouNode,
  company: CompanyNode,
  role: RoleNode,
  contact: ContactNode,
  more: MoreNode,
  placeholder: PlaceholderNode,
};
const edgeTypes = { pulse: PulseEdge };

/** Tracks an element's content size. */
function useElementSize(ref: RefObject<HTMLElement | null>, active = true) {
  const [size, setSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    const el = ref.current;
    if (!el || !active) return;
    const ro = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setSize((prev) =>
        Math.abs(prev.width - width) < 1 && Math.abs(prev.height - height) < 1 ? prev : { width, height },
      );
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref, active]);
  return size;
}

function CopyEmail({ email }: { email: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const t = window.setTimeout(() => setCopied(false), 1500);
    return () => window.clearTimeout(t);
  }, [copied]);
  return (
    <div className="mt-2 flex items-center gap-1 rounded-lg bg-slate-500/[0.07] py-0.5 pl-2.5 pr-0.5 dark:bg-white/[0.05]">
      <span className="min-w-0 flex-1 truncate text-[11px] font-medium text-body" title={email}>
        {email}
      </span>
      <IconButton
        label={copied ? "Copied" : "Copy email"}
        icon={copied ? <Check className="h-3.5 w-3.5 text-emerald-500" /> : <Copy className="h-3.5 w-3.5" />}
        onClick={() => {
          void navigator.clipboard.writeText(email).then(() => setCopied(true));
        }}
      />
    </div>
  );
}

function FloatingTooltip({
  hover,
  anchor,
  onClose,
  onPointerEnter,
  onPointerLeave,
}: {
  hover: HoverState;
  anchor: TooltipAnchor;
  onClose: () => void;
  onPointerEnter: () => void;
  onPointerLeave: () => void;
}) {
  if (!hover) return null;

  const tooltipW = hover.kind === "company" ? 240 : 256;
  const pad = 12;
  // Rendered in a portal with fixed positioning so the graph panel never clips it.
  const left = Math.min(Math.max(anchor.x, tooltipW / 2 + pad), window.innerWidth - tooltipW / 2 - pad);
  // Prefer above the node; flip below when there is no room.
  const below = anchor.y < 220;
  const style: CSSProperties = {
    left,
    top: below ? anchor.y + (anchor.bottomOffset ?? 56) : anchor.y,
    width: tooltipW,
    transform: below ? "translate(-50%, 8px)" : "translate(-50%, -100%) translateY(-8px)",
    pointerEvents: "auto",
  };

  const header = (title: string, subtitle?: string | null, kicker?: string) => (
    <div className="mb-1.5 flex items-start justify-between gap-2">
      <div className="min-w-0">
        {kicker ? <p className="text-[11px] text-muted">{kicker}</p> : null}
        <p className="text-xs font-semibold text-heading">{title}</p>
        {subtitle ? <p className="text-[11px] text-muted">{subtitle}</p> : null}
      </div>
      <IconButton label="Close" icon={<X className="h-3.5 w-3.5" />} onClick={onClose} className="-mr-1 -mt-1" />
    </div>
  );

  let body: ReactNode;
  if (hover.kind === "company") {
    const { label, jobs } = hover.data;
    body = (
      <>
        {header(label)}
        <p className="mb-1 text-[11px] font-medium text-muted">Roles at {label}</p>
        {jobs.length ? (
          <ul className="max-h-32 space-y-1 overflow-y-auto text-[11px] text-body">
            {jobs.map((j) => (
              <li key={j.id} className="flex justify-between gap-2">
                <span className="min-w-0 truncate" title={j.title}>
                  {j.title}
                </span>
                <span className="shrink-0 text-muted">{j.status}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[11px] text-muted">No other roles saved yet.</p>
        )}
      </>
    );
  } else if (hover.kind === "role") {
    body = (
      <>
        {header(hover.data.title, hover.data.status ? `Status: ${hover.data.status}` : null, "Target role")}
      </>
    );
  } else {
    const c = hover.data.contact;
    const email = c.careershift_email || c.email_ai_guess || c.email;
    body = (
      <>
        {header(c.full_name, c.title, undefined)}
        {c.job_title ? <p className="-mt-1 mb-1 text-[11px] text-muted">For {c.job_title}</p> : null}
        <div className="flex flex-wrap gap-1">
          {c.is_cmu_alumni ? <Badge tone="danger">CMU alumni</Badge> : null}
          {c.has_research ? <Badge tone="success">Researched</Badge> : null}
          {hover.data.hasDraft ? <Badge tone="warn">{hover.data.draftChannels.join(" and ")} draft</Badge> : null}
        </div>
        {email ? (
          <CopyEmail email={email} />
        ) : (
          <p className="mt-2 text-[11px] text-muted">No email yet. Look it up from People in Jobs.</p>
        )}
        {c.linkedin_url ? (
          <a
            href={c.linkedin_url}
            target="_blank"
            rel="noreferrer"
            className="mt-1.5 inline-flex items-center gap-1 rounded text-[11px] font-semibold text-sky-700 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-sky-300"
          >
            LinkedIn profile
            <ExternalLink className="h-3 w-3" aria-hidden />
          </a>
        ) : null}
      </>
    );
  }

  return createPortal(
    <div style={style} className="fixed z-[190]" onMouseEnter={onPointerEnter} onMouseLeave={onPointerLeave}>
      {/* Hover bridge between the node and the card. */}
      <div className={cn("absolute left-1/2 h-3 w-24 -translate-x-1/2", below ? "bottom-full" : "top-full")} aria-hidden />
      <div className="select-text rounded-xl border border-slate-200/80 bg-white/95 p-3 shadow-xl shadow-slate-900/10 backdrop-blur-xl dark:border-white/10 dark:bg-slate-900/95 dark:shadow-black/40">
        {body}
      </div>
    </div>,
    document.body,
  );
}

const GRAPH_BOARD_CLASS =
  "bg-gradient-to-b from-slate-50/80 to-sky-50/40 dark:from-white/[0.02] dark:to-sky-950/20";

const NODE_WIDTH: Record<string, number> = {
  company: NODE_SIZE.company.w,
  role: NODE_SIZE.role.w,
  contact: NODE_SIZE.contact.w,
};

function NetworkGraphCanvas({
  spread,
  initialNodes,
  initialEdges,
}: {
  spread: "compact" | "wide";
  initialNodes: Node[];
  initialEdges: Edge[];
}) {
  const wrapperRef = useRef<HTMLDivElement>(null);
  const hideTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const tooltipHovered = useRef(false);
  const [nodes, setNodes, onNodesChange] = useNodesState(initialNodes);
  const [hover, setHover] = useState<HoverState>(null);
  const [anchor, setAnchor] = useState<TooltipAnchor | null>(null);
  const [locked, setLocked] = useState(false);
  const bounds = useElementSize(wrapperRef);
  const { flowToScreenPosition, fitView, zoomIn, zoomOut, getZoom } = useReactFlow();

  const fitOptions = useMemo(
    () => ({ padding: spread === "wide" ? 0.08 : 0.12, maxZoom: spread === "wide" ? 1.25 : 1.1, minZoom: 0.3 }),
    [spread],
  );

  useEffect(() => {
    setNodes(initialNodes);
  }, [initialNodes, setNodes]);

  // Re-centre when the layout or the panel size changes (debounced while a split is dragged).
  useEffect(() => {
    if (!bounds.width || !bounds.height) return;
    const t = window.setTimeout(() => void fitView({ ...fitOptions, duration: 200 }), 80);
    return () => window.clearTimeout(t);
  }, [initialNodes, bounds.width, bounds.height, fitView, fitOptions]);

  const clearHideTimer = useCallback(() => {
    if (hideTimer.current) {
      clearTimeout(hideTimer.current);
      hideTimer.current = null;
    }
  }, []);

  const scheduleHide = useCallback(() => {
    clearHideTimer();
    hideTimer.current = setTimeout(() => {
      if (!tooltipHovered.current) {
        setHover(null);
        setAnchor(null);
      }
    }, 180);
  }, [clearHideTimer]);

  const placeTooltip = useCallback(
    (node: Node) => {
      const w = NODE_WIDTH[node.type ?? ""] ?? 80;
      const flow = flowToScreenPosition({ x: node.position.x + w / 2, y: node.position.y });
      const h = (node.measured?.height ?? 48) * getZoom();
      setAnchor({ x: flow.x, y: flow.y, bottomOffset: h });
    },
    [flowToScreenPosition, getZoom],
  );

  const onNodeEnter: NodeMouseHandler = useCallback(
    (_, node) => {
      if (node.type !== "contact" && node.type !== "company" && node.type !== "role") return;
      clearHideTimer();
      if (node.type === "contact") {
        setHover({ kind: "contact", data: node.data as ContactNodeData });
      } else if (node.type === "company") {
        setHover({ kind: "company", data: node.data as CompanyNodeData });
      } else {
        setHover({ kind: "role", data: node.data as JobNodeData });
      }
      placeTooltip(node);
    },
    [clearHideTimer, placeTooltip],
  );

  const onNodeMove: OnNodeDrag = useCallback(
    (_, node) => {
      if (hover && (node.type === "contact" || node.type === "company" || node.type === "role")) {
        placeTooltip(node);
      }
    },
    [hover, placeTooltip],
  );

  const dismissTooltip = useCallback(() => {
    clearHideTimer();
    tooltipHovered.current = false;
    setHover(null);
    setAnchor(null);
  }, [clearHideTimer]);

  return (
    <div ref={wrapperRef} className="relative h-full w-full">
      <ReactFlow
        nodes={nodes}
        edges={initialEdges}
        onNodesChange={onNodesChange}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        defaultEdgeOptions={{ type: "pulse" }}
        fitView
        fitViewOptions={fitOptions}
        minZoom={0.2}
        maxZoom={2.5}
        nodesDraggable={!locked}
        elementsSelectable={!locked}
        nodesConnectable={false}
        panOnDrag={[1, 2]}
        selectionOnDrag={false}
        panOnScroll
        zoomOnScroll
        zoomOnPinch
        onNodeMouseEnter={onNodeEnter}
        onNodeMouseLeave={scheduleHide}
        onNodeDrag={onNodeMove}
        onNodeDragStop={onNodeMove}
        proOptions={{ hideAttribution: true }}
      >
        <Background gap={20} size={1} color="#94a3b8" className="opacity-25" />
      </ReactFlow>

      <div className="absolute bottom-2 left-2 z-10 flex items-center gap-0.5 rounded-lg border border-slate-200/80 bg-white/85 p-0.5 shadow-sm backdrop-blur dark:border-white/10 dark:bg-slate-900/85">
        <IconButton label="Zoom in" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => void zoomIn({ duration: 150 })} />
        <IconButton label="Zoom out" icon={<Minus className="h-3.5 w-3.5" />} onClick={() => void zoomOut({ duration: 150 })} />
        <IconButton
          label="Fit to view"
          icon={<Maximize className="h-3.5 w-3.5" />}
          onClick={() => void fitView({ ...fitOptions, duration: 200 })}
        />
        <IconButton
          label={locked ? "Unlock layout" : "Lock layout"}
          aria-pressed={locked}
          icon={locked ? <Lock className="h-3.5 w-3.5" /> : <LockOpen className="h-3.5 w-3.5" />}
          onClick={() => setLocked((v) => !v)}
        />
      </div>

      {hover && anchor ? (
        <FloatingTooltip
          hover={hover}
          anchor={anchor}
          onClose={dismissTooltip}
          onPointerEnter={() => {
            clearHideTimer();
            tooltipHovered.current = true;
          }}
          onPointerLeave={() => {
            tooltipHovered.current = false;
            scheduleHide();
          }}
        />
      ) : null}
    </div>
  );
}

function NetworkGraphCanvasRoot(props: { spread: "compact" | "wide"; initialNodes: Node[]; initialEdges: Edge[] }) {
  return (
    <ReactFlowProvider>
      <NetworkGraphCanvas {...props} />
    </ReactFlowProvider>
  );
}

function LegendItem({ className, label, dashed }: { className: string; label: string; dashed?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <span className={cn("h-0 w-3.5 border-t-2", dashed && "border-dashed", className)} aria-hidden />
      {label}
    </span>
  );
}

function Legend({ className }: { className?: string }) {
  return (
    <div className={cn("items-center gap-3 text-[11px] text-muted", className)}>
      <LegendItem className="border-orange-500" label="Draft written" />
      <LegendItem className="border-emerald-600 dark:border-emerald-400" label="Researched" />
      <LegendItem className="border-slate-400" label="Not researched" dashed />
    </div>
  );
}

function NetworkGraphBody({
  job,
  contacts,
  drafts,
  companyJobs,
  researchedCount,
  cmuAlumniCount,
  pipeline,
  fillHeight,
  compact,
  embedded,
  emptyAction,
}: Props) {
  const [fullscreen, setFullscreen] = useState(false);
  const boardRef = useRef<HTMLDivElement>(null);
  const expandedRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const boardSize = useElementSize(boardRef, !fullscreen);
  const expandedSize = useElementSize(expandedRef, fullscreen);

  useEffect(() => {
    if (!fullscreen) return;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFullscreen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [fullscreen]);

  const company = job.company ?? "Company";
  const researched = researchedCount ?? contacts.filter((c) => c.has_research).length;
  const alumni = cmuAlumniCount ?? contacts.filter((c) => c.is_cmu_alumni).length;
  const draftedPeople = useMemo(() => new Set((drafts ?? []).map((d) => d.contact_id)), [drafts]);
  const withDrafts = contacts.filter((c) => draftedPeople.has(c.id)).length;
  const jobs = useMemo(() => companyJobs ?? [], [companyJobs]);

  const activeJob = useMemo(
    () => ({ id: job.id, title: job.title, status: job.status_label || job.status }),
    [job.id, job.title, job.status, job.status_label],
  );

  // Quantise the aspect ratio so small resizes don't rebuild the layout.
  const aspectOf = (s: { width: number; height: number }, fallback: number) =>
    s.width && s.height ? Math.round((s.width / s.height) * 4) / 4 : fallback;
  const inlineAspect = aspectOf(boardSize, 3);
  const wideAspect = aspectOf(expandedSize, 1.8);

  const compactGraph = useMemo(
    () =>
      buildNetworkGraph({
        company,
        companyDomain: job.company_domain,
        companyJobs: jobs,
        activeJob,
        contacts,
        drafts: drafts ?? [],
        aspect: inlineAspect,
        maxContacts: INLINE_MAX_CONTACTS,
      }),
    [company, job.company_domain, jobs, activeJob, contacts, drafts, inlineAspect],
  );

  const wideGraph = useMemo(
    () =>
      fullscreen
        ? buildNetworkGraph({
            company,
            companyDomain: job.company_domain,
            companyJobs: jobs,
            activeJob,
            contacts,
            drafts: drafts ?? [],
            aspect: wideAspect,
          })
        : null,
    [fullscreen, company, job.company_domain, jobs, activeJob, contacts, drafts, wideAspect],
  );

  const graphUi = useMemo(
    () => ({
      emptyAction,
      emptyTitle: pipeline?.people === "done" ? "No contacts found yet" : "No contacts yet",
      onExpand: () => setFullscreen(true),
    }),
    [emptyAction, pipeline?.people],
  );

  const stats = contacts.length
    ? [
        `${contacts.length} ${contacts.length === 1 ? "contact" : "contacts"}`,
        researched ? `${researched} researched` : null,
        withDrafts ? `${withDrafts} with drafts` : null,
        alumni ? `${alumni} CMU alumni` : null,
      ]
        .filter(Boolean)
        .join(" · ")
    : "No contacts yet";

  const graphHeightClass = fillHeight
    ? "h-full min-h-[180px] w-full flex-1"
    : compact
      ? "h-[min(220px,28vh)]"
      : "h-[300px]";

  const header = (
    <div className="mb-2 flex shrink-0 items-center justify-between gap-3">
      <div className="flex min-w-0 items-baseline gap-2">
        <h3 className="shrink-0 text-sm font-semibold text-heading">Your network</h3>
        <p className="truncate text-xs tabular-nums text-muted">{stats}</p>
      </div>
      <div className="flex shrink-0 items-center gap-3">
        {contacts.length ? <Legend className="hidden 2xl:flex" /> : null}
        <IconButton
          label="Expand graph"
          icon={<Maximize2 className="h-3.5 w-3.5" />}
          onClick={() => setFullscreen(true)}
          className="border border-slate-200/80 dark:border-white/10"
        />
      </div>
    </div>
  );

  const inlineBoard = (
    <div ref={boardRef} className={cn("signal-graph relative overflow-hidden rounded-xl", graphHeightClass, GRAPH_BOARD_CLASS)}>
      {!fullscreen ? (
        <NetworkGraphCanvasRoot
          key="inline-graph"
          spread="compact"
          initialNodes={compactGraph.nodes}
          initialEdges={compactGraph.edges}
        />
      ) : (
        <div className="flex h-full items-center justify-center text-xs text-muted">Graph is open in the expanded view</div>
      )}
    </div>
  );

  return (
    <GraphUi.Provider value={graphUi}>
      {embedded ? (
        <div className="flex h-full min-h-0 flex-col">
          {header}
          {inlineBoard}
        </div>
      ) : (
        <div className="glass rounded-2xl p-4">
          {header}
          {inlineBoard}
        </div>
      )}

      {fullscreen && typeof document !== "undefined"
        ? createPortal(
            <div
              role="dialog"
              aria-modal="true"
              aria-label={`${company} network`}
              className="fixed inset-0 z-[180] flex items-center justify-center p-3 sm:p-6"
            >
              <button
                type="button"
                tabIndex={-1}
                aria-label="Close expanded graph"
                className="absolute inset-0 bg-slate-900/40 backdrop-blur-[3px]"
                onClick={() => setFullscreen(false)}
              />
              <div className="glass-float relative z-10 flex h-[min(88vh,860px)] w-[min(96vw,1280px)] flex-col overflow-hidden rounded-2xl">
                <div className="flex shrink-0 items-center justify-between gap-3 border-b border-slate-200/60 px-4 py-3 dark:border-white/10">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-heading">{company} network</p>
                    <p className="truncate text-xs text-muted">
                      {stats}. Drag people to rearrange, scroll to pan, pinch to zoom, hover for details.
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-3">
                    {contacts.length ? <Legend className="hidden lg:flex" /> : null}
                    <IconButton
                      ref={closeRef}
                      label="Close"
                      size="md"
                      icon={<X className="h-4 w-4" />}
                      onClick={() => setFullscreen(false)}
                    />
                  </div>
                </div>
                <div ref={expandedRef} className={cn("relative min-h-0 flex-1", GRAPH_BOARD_CLASS)}>
                  {wideGraph ? (
                    <NetworkGraphCanvasRoot
                      key="expanded-graph"
                      spread="wide"
                      initialNodes={wideGraph.nodes}
                      initialEdges={wideGraph.edges}
                    />
                  ) : null}
                </div>
              </div>
            </div>,
            document.body,
          )
        : null}
    </GraphUi.Provider>
  );
}

export function NetworkFlowGraph(props: Props) {
  return <NetworkGraphBody {...props} />;
}
