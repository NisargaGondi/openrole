"use client";

import { useEffect, useState } from "react";

/** True when viewport is at or below `maxPx` (default tablet breakpoint). */
export function useNarrow(maxPx = 1023): boolean {
  const [narrow, setNarrow] = useState(false);

  useEffect(() => {
    const mq = window.matchMedia(`(max-width: ${maxPx}px)`);
    const apply = () => setNarrow(mq.matches);
    apply();
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, [maxPx]);

  return narrow;
}
