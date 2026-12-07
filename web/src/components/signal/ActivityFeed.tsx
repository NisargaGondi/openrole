"use client";

import { useEffect, useRef } from "react";
import { Check, Circle } from "lucide-react";
import { ResizableCard } from "@/components/signal/ResizableCard";
import type { ActivityLine } from "@/lib/types";
import { cn } from "@/lib/utils";

type Stage = { tag: string; color: string };

const KNOWN_STAGE_TAGS = new Set([
  "scout",
  "careershift",
  "tavily",
  "apollo",
  "research",
  "draft",
  "done",
  "validate",
  "apply",
  "pipeline",
  "live",
]);

function classifyLine(message: string, step?: string | null): Stage | null {
  if (step) {
    const s = step.toLowerCase();
    if (s === "scout") return { tag: "Scout", color: "tag-coral" };
    if (s === "apply") return { tag: "Apply", color: "tag-indigo" };
    if (s === "pipeline" || s === "people" || s === "research" || s === "outreach")
      return { tag: step.charAt(0).toUpperCase() + step.slice(1), color: "tag-violet" };
  }
  const modelTag = message.match(/^\[([^\]]+)\]/);
  if (modelTag) {
    const inner = modelTag[1].trim();
    // Job context tags look like "Company · Role" — not a stage.
    if (inner.includes("·") || inner.includes(" - ")) {
      /* fall through */
    } else if (KNOWN_STAGE_TAGS.has(inner.toLowerCase()) || !inner.includes(" ")) {
      if (!inner.toLowerCase().includes("scout") && KNOWN_STAGE_TAGS.has(inner.toLowerCase())) {
        return { tag: inner, color: "tag-violet" };
      }
    }
  }
  const m = message.toLowerCase();
  if (m.includes("[scout]") || m.includes("scout signal") || m.includes("scout complete") || m.includes("jobspy"))
    return { tag: "Scout", color: "tag-coral" };
  if (m.includes("careershift")) return { tag: "CareerShift", color: "tag-slate" };
  if (m.includes("tavily")) return { tag: "Tavily", color: "tag-sky" };
  if (m.includes("apollo")) return { tag: "Apollo", color: "tag-amber" };
  if (m.includes("batch research") || m.includes("synthes")) return { tag: "Research", color: "tag-violet" };
  if (m.includes("batch draft") || m.includes("outreach")) return { tag: "Draft", color: "tag-indigo" };
  if (m.includes("pipeline") && (m.includes("done") || m.includes("finish"))) return { tag: "Done", color: "tag-ok" };
  if (m.includes("validat")) return { tag: "Validate", color: "tag-slate" };
  return null;
}

/** Strip clock stamps and scout prefix only — keep [Company · Role] for fallback parsing. */
function stripClock(msg: string): string {
  return msg
    .replace(/^\[\d{2}:\d{2}:\d{2}\]\s*/, "")
    .replace(/^\[scout\]\s*/i, "")
    .replace(/^▸\s*/, "")
    .trim();
}

function displayMessage(msg: string): string {
  // Drop leading [Company · Role] from body when we render it separately.
  // Do not strip arbitrary [tags] — those may be stage labels or useful context.
  return stripClock(msg).replace(/^\[[^\]]*[·][^\]]*\]\s*/, "").trim();
}

function contextLabel(line: ActivityLine): string | null {
  const company = (line.company || "").trim();
  const role = (line.role || "").trim();
  if (company && role) return `${company} · ${role}`;
  if (company) return company;
  if (role) return role;
  const m = stripClock(line.message).match(/^\[([^\]]+)\]/);
  if (m && (m[1].includes("·") || m[1].includes(" - "))) return m[1].trim();
  return null;
}

type Props = {
  lines: ActivityLine[];
  onClear?: () => void;
  busy?: boolean;
  busyLabel?: string;
  fillHeight?: boolean;
  /** Persist resize; defaults to live-activity. */
  resizeKey?: string;
};

export function ActivityFeed({
  lines,
  onClear,
  busy = false,
  busyLabel = "Running…",
  fillHeight = false,
  resizeKey = "live-activity",
}: Props) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const prevLen = useRef(0);

  useEffect(() => {
    if (lines.length > prevLen.current && scrollRef.current) {
      scrollRef.current.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
    }
    prevLen.current = lines.length;
  }, [lines.length]);

  const visible = lines.slice(-40);

  return (
    <ResizableCard
      storageKey={resizeKey}
      fill={fillHeight}
      minWidth={180}
      minHeight={120}
      className={cn(fillHeight && "h-full min-h-0")}
    >
      <div className={cn("glass flex h-full min-h-0 flex-col rounded-2xl p-4", !fillHeight && "max-h-[640px]")}>
      <div className="mb-3 flex shrink-0 items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="relative flex h-2 w-2">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-60" />
            <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500" />
          </span>
          <h3 className="text-sm font-bold text-body">Live Activity</h3>
        </div>
        {onClear && (
          <button type="button" onClick={onClear} className="text-xs font-semibold text-indigo-600 dark:text-indigo-300 hover:underline">
            Clear
          </button>
        )}
      </div>

      <div ref={scrollRef} className="activity-log min-h-0 flex-1 overflow-y-auto scroll-smooth px-3 py-4">
        {busy && (
          <p className="mb-3 flex items-center gap-2 rounded-lg bg-white/10 px-3 py-2 text-xs font-semibold text-emerald-100">
            <span className="relative flex h-2 w-2">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-70" />
              <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-400" />
            </span>
            {busyLabel}
          </p>
        )}
        {visible.length === 0 ? (
          <p className="text-sm text-muted">Pipeline events appear here as steps run.</p>
        ) : (
          <ul className="space-y-3">
            {visible.map((line, i) => {
              const stage = classifyLine(line.message, line.step);
              const isDone = stage?.tag === "Done" || line.level === "ok";
              const isNew = i === visible.length - 1;
              const text = displayMessage(line.message);
              const ctx = contextLabel(line);

              return (
                <li
                  key={line.id}
                  className={cn(
                    "flex items-start gap-3 rounded-xl px-3 py-2.5",
                    isNew && "bg-white/8 ring-1 ring-white/10",
                  )}
                >
                  <span
                    className={cn(
                      "mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full",
                      isDone ? "bg-emerald-500/90 text-white" : "bg-indigo-500/25 text-indigo-100",
                    )}
                  >
                    {isDone ? <Check className="h-3.5 w-3.5" /> : <Circle className="h-3 w-3" />}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="mb-1 flex flex-wrap items-center gap-2">
                      {stage && <span className={cn("activity-tag", stage.color)}>{stage.tag}</span>}
                      {line.level === "err" && <span className="activity-tag tag-err">Error</span>}
                      <span className="text-[11px] text-slate-300/80">{line.ago}</span>
                    </div>
                    {ctx ? (
                      <p className="mb-0.5 truncate text-[11px] font-semibold text-sky-200/90">{ctx}</p>
                    ) : null}
                    <p
                      className={cn(
                        "text-sm leading-relaxed",
                        line.level === "ok" && "text-emerald-100",
                        line.level === "err" && "text-red-200",
                        line.level === "warn" && "text-amber-100",
                        (!line.level || line.level === "info") && "text-activity",
                      )}
                    >
                      {text}
                    </p>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <button
        type="button"
        onClick={() => (window.location.href = "/activity")}
        className="mt-3 shrink-0 text-left text-xs font-semibold text-indigo-600 dark:text-indigo-300 hover:underline"
      >
        View all activity
      </button>
      </div>
    </ResizableCard>
  );
}
