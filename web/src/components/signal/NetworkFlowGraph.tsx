"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  Background,
  BaseEdge,
  Controls,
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
import { motion } from "framer-motion";
import { BarChart3, Briefcase, Copy, Lightbulb, Maximize2, User, Users, X } from "lucide-react";
import { CompanyLogo } from "@/components/signal/CompanyLogo";
import {
  buildNetworkGraph,
  type CompanyJobRef,
  type CompanyNodeData,
  type ContactNodeData,
  type JobNodeData,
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
};

type HoverState =
  | { kind: "contact"; data: ContactNodeData }
  | { kind: "company"; data: CompanyNodeData }
  | { kind: "role"; data: JobNodeData }
  | null;

type TooltipAnchor = { x: number; y: number };

function YouNode() {
  return (
    <div className="relative flex h-[80px] w-[80px] cursor-grab items-center justify-center active:cursor-grabbing">
      {[0, 1, 2].map((i) => (
        <motion.span
          key={i}
          className="pointer-events-none absolute inset-0 rounded-full border-2 border-indigo-400/45"
          initial={{ scale: 0.6, opacity: 0.7 }}
          animate={{ scale: 2.2, opacity: 0 }}
          transition={{ duration: 2.6, repeat: Infinity, delay: i * 0.85, ease: "easeOut" }}
        />
      ))}
      <div className="relative z-10 flex h-14 w-14 flex-col items-center justify-center rounded-full border-2 border-indigo-500 bg-gradient-to-br from-indigo-50 to-white shadow-lg shadow-indigo-500/25 dark:from-indigo-950 dark:to-slate-900">
        <Handle type="source" position={Position.Top} className="!border-white !bg-indigo-500" />
        <User className="h-5 w-5 text-indigo-600" />
      </div>
      <p className="pointer-events-none absolute -bottom-4 text-[10px] font-bold text-indigo-900 dark:text-indigo-100">You</p>
    </div>
  );
}

function RoleNode({ data }: { data: JobNodeData }) {
  return (
    <div className="flex w-[144px] cursor-grab flex-col items-center active:cursor-grabbing">
      <Handle type="target" position={Position.Bottom} className="!bg-indigo-500" />
      <Handle type="source" position={Position.Top} className="!bg-indigo-500" />
      <motion.div
        className="w-full rounded-2xl border-2 border-indigo-500 bg-gradient-to-br from-indigo-50 to-white px-2.5 py-2 text-center shadow-md shadow-indigo-300/30 dark:from-indigo-950 dark:to-slate-900"
        animate={{ boxShadow: ["0 4px 14px rgba(99,102,241,0.15)", "0 8px 22px rgba(99,102,241,0.28)", "0 4px 14px rgba(99,102,241,0.15)"] }}
        transition={{ duration: 2.8, repeat: Infinity, ease: "easeInOut" }}
      >
        <Briefcase className="mx-auto mb-1 h-3.5 w-3.5 text-indigo-600" />
        <p className="line-clamp-2 text-[9px] font-bold leading-tight text-indigo-950 dark:text-indigo-50">{data.title}</p>
        {data.status ? (
          <span className="mt-1 inline-block rounded-full bg-indigo-600 px-1.5 py-px text-[7px] font-bold uppercase text-white">
            {data.status}
          </span>
        ) : null}
      </motion.div>
      <p className="mt-1 text-[8px] font-semibold uppercase tracking-wide text-indigo-500">Target role</p>
    </div>
  );
}

function CompanyNode({ data }: { data: CompanyNodeData }) {
  return (
    <div className="flex cursor-grab flex-col items-center gap-1 active:cursor-grabbing">
      <Handle type="target" position={Position.Bottom} className="!bg-indigo-500" />
      <Handle type="source" position={Position.Top} className="!bg-indigo-500" />
      <motion.div animate={{ y: [0, -3, 0] }} transition={{ duration: 3, repeat: Infinity, ease: "easeInOut" }}>
        <CompanyLogo domain={data.domain} company={data.label} size={48} className="!rounded-full ring-2 ring-indigo-200" circular />
      </motion.div>
      <p className="max-w-[110px] truncate text-center text-[10px] font-bold text-slate-800 dark:text-slate-100">{data.label}</p>
    </div>
  );
}

function ContactNode({ data }: { data: ContactNodeData }) {
  const c = data.contact;
  const first = c.full_name.split(" ")[0];
  return (
    <motion.div
      className={cn(
        "relative min-w-[88px] max-w-[96px] cursor-grab rounded-2xl border-2 px-2 py-1.5 text-center shadow-sm active:cursor-grabbing",
        data.hasDraft
          ? "border-orange-400 bg-orange-50 shadow-orange-200/60"
          : c.has_research
            ? "border-violet-400 bg-violet-50 dark:bg-violet-950/40"
            : "border-indigo-200 bg-white dark:bg-slate-900",
      )}
      whileHover={{ scale: 1.05 }}
      transition={{ type: "spring", stiffness: 380, damping: 22 }}
    >
      {data.hasDraft ? (
        <motion.span
          className="pointer-events-none absolute -inset-1 rounded-2xl border border-orange-300/80"
          animate={{ opacity: [0.3, 1, 0.3], scale: [1, 1.04, 1] }}
          transition={{ duration: 1.8, repeat: Infinity }}
        />
      ) : null}
      <Handle type="target" position={Position.Bottom} className="!bg-indigo-400" />
      <p className="truncate text-[10px] font-bold text-slate-800 dark:text-slate-100">{first}</p>
      <p className="line-clamp-2 text-[8px] leading-tight text-slate-500">{(c.title ?? "Contact").slice(0, 32)}</p>
      {data.hasDraft ? (
        <span className="mt-0.5 inline-block rounded-full bg-orange-500 px-1.5 py-px text-[7px] font-bold uppercase text-white">
          Draft
        </span>
      ) : null}
    </motion.div>
  );
}

function InsightNode({ data }: { data: { label: string; icon: string; count?: string } }) {
  const Icon = data.icon === "chart" ? BarChart3 : data.icon === "users" ? Users : Lightbulb;
  return (
    <div className="cursor-grab rounded-xl border border-dashed border-indigo-300/80 bg-indigo-50/50 px-2 py-1.5 text-center active:cursor-grabbing dark:border-indigo-600/50 dark:bg-indigo-950/30">
      <Handle type="target" position={Position.Top} className="!bg-indigo-300" />
      <Icon className="mx-auto h-3.5 w-3.5 text-indigo-500" />
      <p className="text-[8px] font-semibold text-indigo-700 dark:text-indigo-300">{data.label}</p>
      {data.count ? <p className="text-[7px] text-slate-500">{data.count}</p> : null}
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
        <>
          <circle r="5" fill="#f97316" opacity={0.35}>
            <animateMotion dur="2.4s" repeatCount="indefinite" path={path} />
          </circle>
          <circle r="3.5" fill="#f97316">
            <animateMotion dur="1.6s" repeatCount="indefinite" path={path} />
          </circle>
        </>
      ) : null}
    </>
  );
}

const nodeTypes = { you: YouNode, company: CompanyNode, role: RoleNode, contact: ContactNode, insight: InsightNode };
const edgeTypes = { pulse: PulseEdge };

function copyText(text: string) {
  void navigator.clipboard.writeText(text);
}

function FloatingTooltip({
  hover,
  anchor,
  onClose,
  onPointerEnter,
  onPointerLeave,
  bounds,
}: {
  hover: HoverState;
  anchor: TooltipAnchor;
  onClose: () => void;
  onPointerEnter: () => void;
  onPointerLeave: () => void;
  bounds: { width: number; height: number };
}) {
  if (!hover) return null;

  const tooltipW = hover.kind === "company" ? 224 : hover.kind === "role" ? 248 : 240;
  const pad = 12;
  let left = anchor.x;
  let top = anchor.y;
  left = Math.min(Math.max(left, tooltipW / 2 + pad), bounds.width - tooltipW / 2 - pad);
  top = Math.max(top, pad + 80);

  const style: React.CSSProperties = {
    left,
    top,
    transform: "translate(-50%, -100%) translateY(-10px)",
  };

  const cloudClass = "glass-nested rounded-3xl p-3 select-text shadow-[0_12px_40px_rgba(99,102,241,0.15)]";

  const wrapperProps = {
    style: { ...style, pointerEvents: "auto" as const },
    className: "absolute z-50",
    onMouseEnter: onPointerEnter,
    onMouseLeave: onPointerLeave,
  };

  if (hover.kind === "company") {
    const { label, jobs } = hover.data;
    return (
      <div {...wrapperProps}>
        <div className="absolute left-1/2 top-full h-5 w-20 -translate-x-1/2" aria-hidden />
        <div className={cn(cloudClass, "w-56 max-w-[min(16rem,70vw)]")}>
        <div className="absolute -bottom-2 left-1/2 h-3 w-3 -translate-x-1/2 rotate-45 border-b border-r border-indigo-200/90 bg-white dark:border-indigo-800 dark:bg-slate-900" />
        <div className="mb-2 flex items-center justify-between gap-2">
          <p className="text-xs font-bold text-slate-900 dark:text-white">{label}</p>
          <button type="button" onClick={onClose} className="text-slate-400 hover:text-slate-600">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
        <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-indigo-600">Ingested roles</p>
        {jobs.length ? (
          <ul className="max-h-32 space-y-1 overflow-y-auto text-[11px] text-slate-700 dark:text-slate-300">
            {jobs.map((j) => (
              <li key={j.id} className="flex justify-between gap-2">
                <span className="min-w-0 truncate">{j.title}</span>
                <span className="shrink-0 text-slate-400">{j.status}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[11px] text-slate-500">No roles ingested yet.</p>
        )}
        </div>
      </div>
    );
  }

  if (hover.kind === "role") {
    return (
      <div {...wrapperProps}>
        <div className="absolute left-1/2 top-full h-5 w-20 -translate-x-1/2" aria-hidden />
        <div className={cn(cloudClass, "w-62 max-w-[min(17rem,75vw)]")}>
          <div className="absolute -bottom-2 left-1/2 h-3 w-3 -translate-x-1/2 rotate-45 border-b border-r border-indigo-200/90 bg-white dark:border-indigo-800 dark:bg-slate-900" />
          <div className="mb-1 flex items-start justify-between gap-2">
            <div>
              <p className="text-[10px] font-bold uppercase tracking-wide text-indigo-600">Target role</p>
              <p className="text-xs font-bold text-slate-900 dark:text-white">{hover.data.title}</p>
            </div>
            <button type="button" onClick={onClose} className="text-slate-400 hover:text-slate-600">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
          {hover.data.status ? (
            <p className="text-[11px] text-slate-600 dark:text-slate-400">Status: {hover.data.status}</p>
          ) : null}
        </div>
      </div>
    );
  }

  const c = hover.data.contact;
  const email = c.careershift_email || c.email_ai_guess || c.email;
  return (
    <div {...wrapperProps}>
      <div className="absolute left-1/2 top-full h-5 w-20 -translate-x-1/2" aria-hidden />
      <div className={cn(cloudClass, "w-60 max-w-[min(18rem,80vw)]")}>
      <div className="absolute -bottom-2 left-1/2 h-3 w-3 -translate-x-1/2 rotate-45 border-b border-r border-indigo-200/90 bg-white dark:border-indigo-800 dark:bg-slate-900" />
      <div className="mb-1 flex items-start justify-between gap-2">
        <div>
          <p className="text-xs font-bold text-slate-900 dark:text-white">{c.full_name}</p>
          <p className="text-[11px] text-slate-600 dark:text-slate-400">{c.title ?? "—"}</p>
          {c.job_title ? <p className="text-[10px] font-medium text-indigo-600">Role: {c.job_title}</p> : null}
        </div>
        <button type="button" onClick={onClose} className="text-slate-400 hover:text-slate-600">
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
      <div className="mt-1.5 flex flex-wrap gap-1">
        {c.is_cmu_alumni ? <span className="rounded-full bg-red-100 px-2 py-0.5 text-[9px] font-bold text-red-700">Alumni</span> : null}
        {c.has_research ? <span className="rounded-full bg-violet-100 px-2 py-0.5 text-[9px] font-bold text-violet-700">Researched</span> : null}
        {hover.data.hasDraft ? (
          <span className="rounded-full bg-orange-100 px-2 py-0.5 text-[9px] font-bold text-orange-700">
            {hover.data.draftChannels.join(" + ")}
          </span>
        ) : null}
      </div>
      {email ? (
        <div className="mt-2 flex items-center justify-between gap-2 rounded-lg bg-indigo-50 px-2.5 py-1.5 dark:bg-indigo-950/50">
          <span className="min-w-0 flex-1 truncate text-[11px] font-medium text-indigo-900 dark:text-indigo-200">{email}</span>
          <button
            type="button"
            onClick={() => copyText(email)}
            className="shrink-0 rounded-md p-1 text-indigo-600 hover:bg-indigo-100 dark:hover:bg-indigo-900/60"
            title="Copy email"
          >
            <Copy className="h-3.5 w-3.5" />
          </button>
        </div>
      ) : (
        <p className="mt-2 text-[10px] text-slate-500">No email — fetch in Jobs → People.</p>
      )}
      {c.linkedin_url ? (
        <a href={c.linkedin_url} target="_blank" rel="noreferrer" className="mt-1.5 block text-[10px] font-semibold text-indigo-600 hover:underline">
          LinkedIn →
        </a>
      ) : null}
      </div>
    </div>
  );
}

const GRAPH_BOARD_CLASS =
  "bg-gradient-to-b from-white/60 to-indigo-50/30 dark:from-slate-900/40 dark:to-indigo-950/20";

function NetworkGraphCanvas({
  spread,
  initialNodes,
  initialEdges,
  canvasKey,
}: {
  spread: "compact" | "wide";
  initialNodes: Node[];
  initialEdges: Edge[];
  canvasKey: string;
}) {
  const wrapperRef = useRef<HTMLDivElement>(null);
  const hideTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const tooltipHovered = useRef(false);
  const [nodes, setNodes, onNodesChange] = useNodesState(initialNodes);
  const [hover, setHover] = useState<HoverState>(null);
  const [anchor, setAnchor] = useState<TooltipAnchor | null>(null);
  const [bounds, setBounds] = useState({ width: 400, height: 300 });
  const { flowToScreenPosition, fitView } = useReactFlow();

  useEffect(() => {
    setNodes(initialNodes);
  }, [initialNodes, setNodes]);

  useEffect(() => {
    const t = window.setTimeout(() => fitView({ padding: spread === "wide" ? 0.06 : 0.28, duration: 200 }), 50);
    return () => window.clearTimeout(t);
  }, [canvasKey, fitView, spread]);

  useEffect(() => {
    const el = wrapperRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => {
      setBounds({ width: entry.contentRect.width, height: entry.contentRect.height });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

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
      const w =
        node.type === "company" ? 100 : node.type === "role" ? 144 : node.type === "contact" ? 96 : 80;
      const flow = flowToScreenPosition({ x: node.position.x + w / 2, y: node.position.y });
      const rect = wrapperRef.current?.getBoundingClientRect();
      if (!rect) return;
      setAnchor({ x: flow.x - rect.left, y: flow.y - rect.top });
      setBounds({ width: rect.width, height: rect.height });
    },
    [flowToScreenPosition],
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
        minZoom={0.2}
        maxZoom={2.5}
        nodesDraggable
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
        <Background gap={20} size={1} color="#c7d2fe" className="opacity-40" />
        <Controls showInteractive className="!rounded-xl !border-indigo-100 !shadow-md" />
      </ReactFlow>
      {hover && anchor ? (
        <FloatingTooltip
          hover={hover}
          anchor={anchor}
          bounds={bounds}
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

function NetworkGraphCanvasRoot(props: {
  spread: "compact" | "wide";
  initialNodes: Node[];
  initialEdges: Edge[];
  canvasKey: string;
}) {
  return (
    <ReactFlowProvider>
      <NetworkGraphCanvas {...props} />
    </ReactFlowProvider>
  );
}

function NetworkGraphBody({
  job,
  contacts,
  drafts,
  companyJobs,
  researchedCount,
  cmuAlumniCount,
  fillHeight,
  compact,
  embedded,
}: Props) {
  const [fullscreen, setFullscreen] = useState(false);

  useEffect(() => {
    if (!fullscreen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFullscreen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [fullscreen]);

  const company = job.company ?? "Company";
  const researched = researchedCount ?? contacts.filter((c) => c.has_research).length;
  const alumni = cmuAlumniCount ?? contacts.filter((c) => c.is_cmu_alumni).length;
  const jobs = useMemo(() => companyJobs ?? [], [companyJobs]);

  const activeJob = useMemo(
    () => ({ id: job.id, title: job.title, status: job.status_label || job.status }),
    [job.id, job.title, job.status, job.status_label],
  );

  const compactGraph = useMemo(
    () =>
      buildNetworkGraph({
        company,
        companyDomain: job.company_domain,
        companyJobs: jobs,
        activeJob,
        contacts,
        drafts: drafts ?? [],
        researched,
        alumni,
        spread: "compact",
      }),
    [company, job.company_domain, jobs, activeJob, contacts, drafts, researched, alumni],
  );

  const wideGraph = useMemo(
    () =>
      buildNetworkGraph({
        company,
        companyDomain: job.company_domain,
        companyJobs: jobs,
        activeJob,
        contacts,
        drafts: drafts ?? [],
        researched,
        alumni,
        spread: "wide",
      }),
    [company, job.company_domain, jobs, activeJob, contacts, drafts, researched, alumni],
  );

  const graphHeightClass = fillHeight
    ? "h-full min-h-0 w-full flex-1"
    : compact
      ? "h-[min(220px,28vh)]"
      : "h-[300px]";

  const header = (
    <div className="mb-2 flex shrink-0 flex-wrap items-center justify-between gap-2">
      <h3 className="text-sm font-bold text-slate-800 dark:text-slate-100">Your Signal Network</h3>
      <div className="flex items-center gap-2">
        <p className="hidden text-[10px] text-slate-500 sm:block">Drag nodes · scroll to zoom</p>
        <button
          type="button"
          onClick={() => setFullscreen(true)}
          className="rounded-lg p-1.5 text-slate-500 ring-1 ring-slate-200 transition hover:bg-slate-50 hover:text-indigo-600"
          title="Full screen graph"
        >
          <Maximize2 className="h-4 w-4" />
        </button>
      </div>
    </div>
  );

  const inlineBoard = (
    <div className={cn("signal-graph relative overflow-hidden rounded-xl", graphHeightClass, GRAPH_BOARD_CLASS)}>
      {!fullscreen ? (
        <NetworkGraphCanvasRoot
          key="inline-graph"
          canvasKey="inline-graph"
          spread="compact"
          initialNodes={compactGraph.nodes}
          initialEdges={compactGraph.edges}
        />
      ) : (
        <div className="flex h-full items-center justify-center text-xs text-slate-400">Graph expanded</div>
      )}
    </div>
  );

  return (
    <>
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
            <div className="fixed inset-0 z-[180] flex items-center justify-center p-3 sm:p-6">
              <button
                type="button"
                aria-label="Close expanded graph"
                className="absolute inset-0 bg-slate-900/35 backdrop-blur-[3px]"
                onClick={() => setFullscreen(false)}
              />
              <div
                className={cn(
                  "glass-float relative z-10 flex w-[min(96vw,1280px)] flex-col overflow-hidden rounded-3xl",
                  "h-[min(88vh,860px)]",
                )}
              >
                <div className="flex shrink-0 items-center justify-between gap-3 border-b glass-divider px-4 py-3">
                  <div>
                    <p className="text-sm font-bold text-slate-900 dark:text-white">Signal Network — {company}</p>
                    <p className="text-xs text-slate-500">Drag nodes · hover cloud cards to copy · orange = drafts</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setFullscreen(false)}
                    className="glass-nested rounded-xl p-2 text-slate-600 transition hover:bg-white/50 dark:text-slate-300"
                  >
                    <X className="h-5 w-5" />
                  </button>
                </div>
                <div className={cn("relative min-h-0 flex-1", GRAPH_BOARD_CLASS)}>
                  <NetworkGraphCanvasRoot
                    key="expanded-graph"
                    canvasKey="expanded-graph"
                    spread="wide"
                    initialNodes={wideGraph.nodes}
                    initialEdges={wideGraph.edges}
                  />
                </div>
              </div>
            </div>,
            document.body,
          )
        : null}
    </>
  );
}

export function NetworkFlowGraph(props: Props) {
  return <NetworkGraphBody {...props} />;
}
