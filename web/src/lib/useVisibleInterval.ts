"use client";

import { useEffect } from "react";

/** Poll only while the tab is visible — hidden tabs were stacking API work and freezing Jobs. */
export function useVisibleInterval(fn: () => void, ms: number, enabled = true) {
  useEffect(() => {
    if (!enabled) return;
    let timer: ReturnType<typeof setInterval> | undefined;

    const tick = () => {
      if (typeof document !== "undefined" && document.visibilityState !== "visible") return;
      fn();
    };

    const start = () => {
      if (timer) clearInterval(timer);
      timer = setInterval(tick, ms);
    };

    const onVis = () => {
      if (document.visibilityState === "visible") {
        tick();
        start();
      } else if (timer) {
        clearInterval(timer);
        timer = undefined;
      }
    };

    tick();
    start();
    document.addEventListener("visibilitychange", onVis);
    return () => {
      if (timer) clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [fn, ms, enabled]);
}
