"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { ApiBuildBanner } from "@/components/signal/ApiBuildBanner";
import { DailySignalBar } from "@/components/signal/DailySignalBar";
import { cn } from "@/lib/utils";

/** Bottom padding of <main> (px): pb-3 normally, pb-20 while a floating tip is shown. */
const BOTTOM_PAD = 12;
const BOTTOM_PAD_WITH_TIP = 80;

/**
 * Page frame under the top nav: optional API banner, then <main>. Every page shares the same
 * side margins as the nav (px-2 / md:px-3) and an 8px gap below it.
 *
 * Full-height pages (.page-fit, .signal-page) size themselves with --signal-chrome-h. The value in
 * globals.css is a per-breakpoint guess; here it is kept equal to the real space above the page
 * (nav, banner when shown, top padding), plus room for a floating tip, so those pages fit the
 * viewport exactly instead of scrolling by a few pixels.
 */
export function AppChrome({ children }: { children: ReactNode }) {
  // The tip component reports whether it floats over the page; nothing is reserved until it says so.
  const [tipOpen, setTipOpen] = useState(false);
  const mainRef = useRef<HTMLElement>(null);
  const bannerRef = useRef<HTMLDivElement>(null);

  const onTipOpenChange = useCallback((open: boolean) => {
    setTipOpen(open);
  }, []);

  useEffect(() => {
    const main = mainRef.current;
    if (!main || typeof ResizeObserver === "undefined") return;
    const nav = document.querySelector<HTMLElement>("[data-app-nav]");
    const root = document.documentElement;
    const update = () => {
      const top =
        main.getBoundingClientRect().top + window.scrollY + (parseFloat(getComputedStyle(main).paddingTop) || 0);
      const reserve = tipOpen ? BOTTOM_PAD_WITH_TIP - BOTTOM_PAD : 0;
      root.style.setProperty("--signal-chrome-h", `${Math.round(top + reserve)}px`);
    };
    update();
    const ro = new ResizeObserver(update);
    if (nav) ro.observe(nav);
    if (bannerRef.current) ro.observe(bannerRef.current);
    window.addEventListener("resize", update);
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", update);
    };
  }, [tipOpen]);

  return (
    <>
      <div ref={bannerRef}>
        <ApiBuildBanner />
      </div>
      <main ref={mainRef} className={cn("w-full px-2 pt-2 md:px-3", tipOpen ? "pb-20" : "pb-3")}>
        {children}
      </main>
      <DailySignalBar onOpenChange={onTipOpenChange} />
    </>
  );
}
