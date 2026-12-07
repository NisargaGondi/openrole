"use client";

import { Sparkles, X } from "lucide-react";
import { useEffect, useState } from "react";

export const TIP_DISMISS_KEY = "openrole_tip_dismissed_v1";

type Props = {
  onOpenChange?: (open: boolean) => void;
};

export function DailySignalBar({ onOpenChange }: Props) {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let next = true;
    try {
      if (localStorage.getItem(TIP_DISMISS_KEY) === "1") next = false;
    } catch {
      /* ignore */
    }
    setOpen(next);
    onOpenChange?.(next);
  }, [onOpenChange]);

  const dismiss = () => {
    setOpen(false);
    onOpenChange?.(false);
    try {
      localStorage.setItem(TIP_DISMISS_KEY, "1");
    } catch {
      /* ignore */
    }
  };

  if (!open) return null;
  return (
    <div className="fixed bottom-4 left-1/2 z-40 w-[min(640px,calc(100%-2rem))] -translate-x-1/2">
      <div className="glass-float flex items-center gap-3 rounded-full px-4 py-2.5">
        <Sparkles className="h-4 w-4 shrink-0 text-emerald-500/80" />
        <div className="min-w-0 flex-1">
          <p className="text-[11px] font-medium text-muted">Tip</p>
          <p className="truncate text-sm text-body">Qualify a role before drafting outreach.</p>
        </div>
        <button
          type="button"
          onClick={dismiss}
          className="shrink-0 rounded-full p-1.5 text-muted transition hover:bg-slate-100 hover:text-heading dark:hover:bg-slate-800"
          aria-label="Dismiss tip"
        >
          <X className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
}
