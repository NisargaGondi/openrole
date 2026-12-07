"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { ApiBuildBanner } from "@/components/signal/ApiBuildBanner";
import { DailySignalBar, TIP_DISMISS_KEY } from "@/components/signal/DailySignalBar";
import { cn } from "@/lib/utils";

/** Main + tip bar: only reserve bottom padding while the tip is visible. */
export function AppChrome({ children }: { children: ReactNode }) {
  const [tipOpen, setTipOpen] = useState(false);

  useEffect(() => {
    try {
      setTipOpen(localStorage.getItem(TIP_DISMISS_KEY) !== "1");
    } catch {
      setTipOpen(true);
    }
  }, []);

  const onTipOpenChange = useCallback((open: boolean) => {
    setTipOpen(open);
  }, []);

  return (
    <>
      <ApiBuildBanner />
      <main className={cn("w-full px-2 pt-1 md:px-3", tipOpen ? "pb-20" : "pb-3")}>{children}</main>
      <DailySignalBar onOpenChange={onTipOpenChange} />
    </>
  );
}
