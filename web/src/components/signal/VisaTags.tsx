"use client";

import { Badge } from "@/components/signal/ui";
import { deriveVisaTags, type VisaSummary, type VisaTagVariant } from "@/lib/visa";
import { cn } from "@/lib/utils";

const TONE: Record<VisaTagVariant, "success" | "info" | "danger" | "neutral"> = {
  opt: "success",
  cpt: "success",
  stem: "success",
  sponsor: "info",
  no_sponsor: "danger",
  unknown: "neutral",
};

type Props = {
  visa?: VisaSummary | null;
  size?: "sm" | "md";
  /** Show at most this many tags; the rest collapse into a "+N" tag with a tooltip. */
  limit?: number;
  className?: string;
};

export function VisaTags({ visa, size = "sm", limit, className }: Props) {
  const tags = deriveVisaTags(visa);
  if (!tags.length) return null;
  const shown = limit && tags.length > limit ? tags.slice(0, limit) : tags;
  const hidden = tags.slice(shown.length);
  const sizeClass = size === "md" ? "h-6 px-2.5 text-[11px]" : undefined;

  return (
    <div className={cn("flex flex-wrap items-center gap-1", className)}>
      {shown.map((tag) => (
        <Badge
          key={tag.id}
          tone={TONE[tag.variant]}
          title={tag.title}
          className={cn(
            sizeClass,
            tag.variant === "unknown" &&
              "bg-slate-500/[0.07] font-medium text-slate-500 dark:bg-white/[0.04] dark:text-slate-400",
          )}
        >
          {tag.label}
        </Badge>
      ))}
      {hidden.length ? (
        <Badge
          tone="neutral"
          title={hidden.map((t) => t.label).join(", ")}
          className={cn("tabular-nums", sizeClass)}
        >
          +{hidden.length}
        </Badge>
      ) : null}
    </div>
  );
}
