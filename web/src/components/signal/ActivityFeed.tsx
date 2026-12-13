"use client";

import { useEffect, useRef } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Activity, AlertCircle, Check, Loader2 } from "lucide-react";
import { ResizableCard } from "@/components/signal/ResizableCard";
import { Badge, Button, EmptyState } from "@/components/signal/ui";
import type { ActivityLine } from "@/lib/types";
import { cn } from "@/lib/utils";

type Tone = "neutral" | "info" | "success" | "warn" | "danger" | "violet";
type Stage = { tag: string; color: Tone };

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
    if (s === "scout") return { tag: "Scout", color: "warn" };
    if (s === "apply") return { tag: "Apply", color: "info" };
    if (s === "pipeline" || s === "people" || s === "research" || s === "outreach")
      return { tag: step.charAt(0).toUpperCase() + step.slice(1), color: "violet" };
  }
  const modelTag = message.match(/^\[([^\]]+)\]/);
  if (modelTag) {
    const inner = modelTag[1].trim();
    // Job context tags look like "Company · Role" — not a stage.
    if (inner.includes("·") || inner.includes(" - ")) {
      /* fall through */
    } else if (KNOWN_STAGE_TAGS.has(inner.toLowerCase()) || !inner.includes(" ")) {
      if (!inner.toLowerCase().includes("scout") && KNOWN_STAGE_TAGS.has(inner.toLowerCase())) {
        return { tag: inner, color: "violet" };
      }
    }
  }
  const m = message.toLowerCase();
  if (m.includes("[scout]") || m.includes("scout signal") || m.includes("scout complete") || m.includes("jobspy"))
    return { tag: "Scout", color: "warn" };
  if (m.includes("careershift")) return { tag: "CareerShift", color: "neutral" };
  if (m.includes("tavily")) return { tag: "Tavily", color: "info" };
  if (m.includes("apollo")) return { tag: "Apollo", color: "warn" };
  if (m.includes("batch research") || m.includes("synthes")) return { tag: "Research", color: "violet" };
  if (m.includes("batch draft") || m.includes("outreach")) return { tag: "Draft", color: "info" };
  if (m.includes("pipeline") && (m.includes("done") || m.includes("finish"))) return { tag: "Done", color: "success" };
  if (m.includes("validat")) return { tag: "Validate", color: "neutral" };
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
  const text = stripClock(msg).replace(/^\[[^\]]*[·][^\]]*\]\s*/, "").trim();
  const contacts = text.match(/^Gathering evidence for (\d+) contact\(s\) in parallel/i);
  if (contacts) return `Researching ${contacts[1]} ${contacts[1] === "1" ? "contact" : "contacts"}`;
  const briefs = text.match(/^(?:\[[^\]]+\] )?writing (\d+) research brief\(s\) in parallel/i);
  if (briefs) return `Writing ${briefs[1]} research ${briefs[1] === "1" ? "brief" : "briefs"}`;
  return text;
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

function capitalize(s: string) {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

export function ActivityFeed({
  lines,
  onClear,
  busy = false,
  busyLabel = "Running…",
  fillHeight = false,
  resizeKey = "live-activity",
}: Props) {
  const pathname = usePathname();
  const scrollRef = useRef<HTMLDivElement>(null);
  const prevLen = useRef(0);

  useEffect(() => {
    if (lines.length > prevLen.current && scrollRef.current) {
      scrollRef.current.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
    }
    prevLen.current = lines.length;
  }, [lines.length]);

  const visible = lines.slice(-40);
  const onActivityPage = pathname === "/activity";

  return (
    <ResizableCard
      storageKey={resizeKey}
      fill={fillHeight}
      minWidth={180}
      minHeight={120}
      className={cn(fillHeight && "h-full min-h-0")}
    >
      <section
        aria-label="Live activity"
        className={cn("glass flex h-full min-h-0 flex-col rounded-2xl p-3", !fillHeight && "max-h-[640px]")}
      >
        <div className="mb-2 flex shrink-0 items-center justify-between gap-2 px-1">
          <div className="flex min-w-0 items-center gap-2">
            <span className="relative flex h-2 w-2 shrink-0" aria-hidden>
              {busy ? (
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-60" />
              ) : null}
              <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500" />
            </span>
            <h3 className="truncate text-sm font-semibold text-heading">Live activity</h3>
          </div>
          {onClear && visible.length ? (
            <Button variant="ghost" size="sm" onClick={onClear} title="Clear the activity log">
              Clear
            </Button>
          ) : null}
        </div>

        <div
          ref={scrollRef}
          className="min-h-0 flex-1 overflow-y-auto overscroll-contain rounded-xl bg-slate-500/[0.04] p-1.5 dark:bg-white/[0.02]"
        >
          {busy ? (
            <p className="mb-1.5 flex items-center gap-2 rounded-lg bg-emerald-500/10 px-2.5 py-2 text-xs font-medium text-emerald-800 dark:text-emerald-200">
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden />
              {busyLabel}
            </p>
          ) : null}
          {visible.length === 0 ? (
            busy ? null : (
              <EmptyState
                icon={<Activity className="h-4 w-4" />}
                title="No activity yet"
                description="Steps you run show up here as they happen."
                className="h-full py-6"
              />
            )
          ) : (
            <ul className="space-y-1" aria-live="polite">
              {visible.map((line, i) => {
                const stage = classifyLine(line.message, line.step);
                const isDone = stage?.tag === "Done" || line.level === "ok";
                const isError = line.level === "err";
                const isNew = i === visible.length - 1;
                const text = displayMessage(line.message);
                const ctx = contextLabel(line);

                return (
                  <li
                    key={line.id}
                    className={cn(
                      "flex items-start gap-2.5 rounded-lg px-2 py-2",
                      isNew && "bg-white/70 ring-1 ring-slate-200/70 dark:bg-white/[0.05] dark:ring-white/10",
                    )}
                  >
                    <span
                      className={cn(
                        "mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full",
                        isError
                          ? "bg-rose-500/15 text-rose-600 dark:text-rose-300"
                          : isDone
                            ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
                            : "bg-sky-500/10 text-sky-600 dark:text-sky-300",
                      )}
                      aria-hidden
                    >
                      {isError ? (
                        <AlertCircle className="h-3 w-3" />
                      ) : isDone ? (
                        <Check className="h-3 w-3" strokeWidth={2.5} />
                      ) : (
                        <span className="h-1.5 w-1.5 rounded-full bg-current" />
                      )}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="mb-0.5 flex flex-wrap items-center gap-1.5">
                        {stage ? <Badge tone={stage.color}>{capitalize(stage.tag)}</Badge> : null}
                        {isError ? <Badge tone="danger">Error</Badge> : null}
                        <span className="text-[11px] tabular-nums text-muted">
                          {line.ago === "live" ? "Just now" : line.ago}
                        </span>
                      </div>
                      {ctx ? (
                        <p className="text-xs font-medium leading-snug text-body [overflow-wrap:anywhere]" title={ctx}>
                          {ctx}
                        </p>
                      ) : null}
                      <p
                        className={cn(
                          "text-xs leading-relaxed [overflow-wrap:anywhere]",
                          isError ? "text-rose-700 dark:text-rose-300" : "text-body",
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

        {onActivityPage ? null : (
          <Link
            href="/activity"
            className="mt-2 inline-flex h-7 shrink-0 items-center self-start rounded-lg px-2 text-[11px] font-semibold text-slate-600 outline-none transition hover:bg-slate-100/80 hover:text-slate-900 focus-visible:ring-2 focus-visible:ring-sky-500/40 dark:text-slate-300 dark:hover:bg-white/[0.06] dark:hover:text-white"
          >
            View all activity
          </Link>
        )}
      </section>
    </ResizableCard>
  );
}
