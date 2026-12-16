"use client";

import { Suspense } from "react";
import dynamic from "next/dynamic";

const JobsWorkspace = dynamic(
  () => import("@/components/signal/JobsWorkspace").then((module) => module.JobsWorkspace),
  { ssr: false, loading: () => <p className="py-20 text-center text-muted">Loading jobs…</p> },
);

export default function JobsPage() {
  return (
    <div className="page-fit jobs-page overflow-hidden">
      <Suspense fallback={<p className="py-20 text-center text-slate-500">Loading jobs…</p>}>
        <JobsWorkspace />
      </Suspense>
    </div>
  );
}
