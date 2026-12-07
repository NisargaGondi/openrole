"use client";

import type { ReactNode } from "react";
import { SplitGroup, SplitHandle, SplitPanel } from "@/components/signal/SplitLayout";
import { useNarrow } from "@/lib/useNarrow";
import { cn } from "@/lib/utils";

type Props = {
  title: string;
  subtitle?: string;
  main: ReactNode;
  sidebar: ReactNode;
  className?: string;
  /** Storage prefix for resize persistence on this page. */
  resizeKey?: string;
};

/** Two-column page layout that fills the viewport below the nav. Stacks on narrow screens. */
export function PageShell({ title, subtitle, main, sidebar, className, resizeKey }: Props) {
  const key = resizeKey ?? title.toLowerCase().replace(/\s+/g, "-");
  const narrow = useNarrow();

  return (
    <div className={cn("page-fit overflow-hidden", className)}>
      <SplitGroup
        id={`${key}-shell-v3`}
        orientation={narrow ? "vertical" : "horizontal"}
        className="min-h-0 flex-1"
      >
        <SplitPanel id={`${key}-main`} defaultSize={narrow ? 62 : 68} minSize={narrow ? 35 : 45}>
          <div
            className={cn(
              "flex h-full min-h-0 flex-col gap-2 overflow-hidden",
              narrow ? "pb-1" : "pr-1",
            )}
          >
            <header className="glass-float shrink-0 rounded-2xl px-3 py-2.5">
              <h1 className="text-xl font-semibold text-heading">{title}</h1>
              {subtitle ? <p className="text-sm text-slate-500">{subtitle}</p> : null}
            </header>
            <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-hidden">{main}</div>
          </div>
        </SplitPanel>
        <SplitHandle />
        <SplitPanel
          id={`${key}-sidebar`}
          defaultSize={narrow ? 38 : 32}
          minSize={narrow ? 25 : 22}
          maxSize={narrow ? 55 : 45}
        >
          <div
            className={cn(
              "flex h-full min-h-0 flex-col gap-2 overflow-hidden",
              narrow ? "pt-1" : "pl-1",
            )}
          >
            {sidebar}
          </div>
        </SplitPanel>
      </SplitGroup>
    </div>
  );
}
