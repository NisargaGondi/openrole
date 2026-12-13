"use client";

import { Lightbulb, X } from "lucide-react";
import { useEffect, useSyncExternalStore } from "react";
import { IconButton } from "@/components/signal/ui";
import { cn } from "@/lib/utils";

export const TIP_DISMISS_KEY = "openrole_tip_dismissed_v1";

/** Same-tab change notification (the `storage` event only fires in other tabs). */
const TIP_EVENT = "openrole:tip-dismissed";

function subscribe(onChange: () => void) {
  window.addEventListener("storage", onChange);
  window.addEventListener(TIP_EVENT, onChange);
  return () => {
    window.removeEventListener("storage", onChange);
    window.removeEventListener(TIP_EVENT, onChange);
  };
}

/** Fallback when storage is unavailable, so a dismissed tip stays hidden until reload. */
let dismissedThisPage = false;

function readDismissed(): boolean {
  if (dismissedThisPage) return true;
  try {
    return localStorage.getItem(TIP_DISMISS_KEY) === "1";
  } catch {
    return true;
  }
}

type Props = {
  onOpenChange?: (open: boolean) => void;
};

/**
 * Global slot kept for AppChrome. The tip used to float over every page; it is now a quiet
 * inline hint on Signal (<SignalTip />), so this renders nothing and tells the shell not to
 * reserve space for it. Reported after mount so it wins over the shell's own first read.
 */
export function DailySignalBar({ onOpenChange }: Props) {
  useEffect(() => {
    if (!onOpenChange) return;
    const id = window.setTimeout(() => onOpenChange(false), 0);
    return () => window.clearTimeout(id);
  }, [onOpenChange]);
  return null;
}

/** One-line tip shown inline on Signal until dismissed (dismissal is remembered). */
export function SignalTip({ className }: { className?: string }) {
  // Server snapshot = dismissed, so nothing renders until the client has read storage.
  const dismissed = useSyncExternalStore(subscribe, readDismissed, () => true);
  if (dismissed) return null;

  const dismiss = () => {
    dismissedThisPage = true;
    try {
      localStorage.setItem(TIP_DISMISS_KEY, "1");
    } catch {
      /* private mode: stays hidden until the next page load */
    }
    window.dispatchEvent(new Event(TIP_EVENT));
  };

  return (
    <div className={cn("flex min-w-0 items-center gap-1.5 text-xs text-muted", className)}>
      <Lightbulb className="h-3.5 w-3.5 shrink-0 text-amber-500 dark:text-amber-400" aria-hidden />
      <p className="min-w-0 truncate" title="Qualify a role before drafting outreach.">
        <span className="font-medium text-body">Tip:</span> qualify a role before drafting outreach.
      </p>
      <IconButton label="Dismiss tip" icon={<X className="h-3.5 w-3.5" />} onClick={dismiss} />
    </div>
  );
}
