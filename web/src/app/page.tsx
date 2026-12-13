"use client";

import { Suspense } from "react";
import { MissionControl, SignalSkeleton } from "@/components/signal/MissionControl";

export default function HomePage() {
  return (
    <Suspense fallback={<SignalSkeleton />}>
      <MissionControl />
    </Suspense>
  );
}
