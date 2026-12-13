"use client";

import { Suspense } from "react";
import { JobsWorkspace } from "@/components/signal/JobsWorkspace";

export default function JobsPage() {
  return (
    <div className="page-fit jobs-page overflow-hidden">
      <Suspense fallback={<p className="py-20 text-center text-slate-500">Loading jobs…</p>}>
        <JobsWorkspace />
      </Suspense>
    </div>
  );
}
