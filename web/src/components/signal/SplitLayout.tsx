"use client";

import { useSyncExternalStore, type ReactNode } from "react";
import {
  Group,
  Panel,
  Separator,
  useDefaultLayout,
  type LayoutStorage,
} from "react-resizable-panels";
import { cn } from "@/lib/utils";

const subscribeToMount = () => () => {};
const clientReady = () => true;
const serverReady = () => false;

type Orientation = "horizontal" | "vertical";

/** Always exposes getItem/setItem — raw localStorage can be missing/mocked under SSR or locked-down webviews. */
const layoutStorage: LayoutStorage = {
  getItem(name) {
    try {
      if (typeof window === "undefined") return null;
      return window.localStorage.getItem(name);
    } catch {
      return null;
    }
  },
  setItem(name, value) {
    try {
      if (typeof window === "undefined") return;
      window.localStorage.setItem(name, value);
    } catch {
      /* private mode / quota */
    }
  },
};

/** v4 treats bare numbers as pixels — always emit percentage strings. */
function asPercent(value: number | string | undefined, fallback?: string): string | undefined {
  if (value == null) return fallback;
  if (typeof value === "string") {
    if (/%$|[a-z]+$/i.test(value.trim())) return value;
    return `${value}%`;
  }
  return `${value}%`;
}

type SplitGroupProps = {
  /** Stable id for layout persistence (bump suffix when layout schema changes). */
  id: string;
  orientation?: Orientation;
  className?: string;
  children: ReactNode;
};

/**
 * Sibling-aware panel group (react-resizable-panels v4).
 * Dragging one panel grows/shrinks neighbors; sizes stay inside the group.
 */
export function SplitGroup({
  id,
  orientation = "horizontal",
  className,
  children,
}: SplitGroupProps) {
  const { defaultLayout, onLayoutChanged } = useDefaultLayout({
    id: `openrole-split:${id}`,
    storage: layoutStorage,
  });

  // Saved panel widths are browser-specific. Mount the group after hydration.
  const mounted = useSyncExternalStore(subscribeToMount, clientReady, serverReady);
  if (!mounted) return <div aria-busy="true" className={cn("h-full min-h-0 w-full", className)} />;

  return (
    <Group
      id={id}
      orientation={orientation}
      className={cn("h-full min-h-0 w-full", className)}
      defaultLayout={defaultLayout}
      onLayoutChanged={onLayoutChanged}
    >
      {children}
    </Group>
  );
}

type SplitPanelProps = {
  id: string;
  children: ReactNode;
  className?: string;
  /** Percent of the group (0–100). Never pixels. */
  defaultSize?: number;
  minSize?: number;
  maxSize?: number;
};

export function SplitPanel({
  id,
  children,
  className,
  defaultSize,
  minSize = 15,
  maxSize,
}: SplitPanelProps) {
  return (
    <Panel
      id={id}
      defaultSize={asPercent(defaultSize)}
      minSize={asPercent(minSize)}
      maxSize={asPercent(maxSize)}
      className={cn("min-h-0 min-w-0", className)}
    >
      <div className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden">{children}</div>
    </Panel>
  );
}

/** Bare separator (custom children break hit-targets in v4). Quiet at rest; tints on hover, keyboard focus and drag. */
export function SplitHandle({ className }: { className?: string }) {
  return (
    <Separator
      className={cn(
        "bg-slate-400/15 outline-none transition-colors dark:bg-white/[0.06]",
        "data-[separator=hover]:bg-sky-500/40 data-[separator=focus]:bg-sky-500/50 data-[separator=active]:bg-sky-500/70",
        className,
      )}
    />
  );
}
