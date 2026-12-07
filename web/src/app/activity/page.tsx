"use client";

import { useCallback, useState } from "react";
import Link from "next/link";
import { ActivityFeed } from "@/components/signal/ActivityFeed";
import { api } from "@/lib/api";
import type { ActivityLine } from "@/lib/types";
import { useVisibleInterval } from "@/lib/useVisibleInterval";

export default function ActivityPage() {
  const [lines, setLines] = useState<ActivityLine[]>([]);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    api
      .activity(300)
      .then((a) => {
        setLines(a.lines);
        setError(null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load activity"));
  }, []);

  useVisibleInterval(refresh, 8000);

  return (
    <div className="mx-auto max-w-3xl px-3 py-4">
      <div className="mb-4 flex items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-heading">Live Activity</h1>
          <p className="text-sm text-slate-500">Scout, pipeline, and outreach events.</p>
        </div>
        <Link href="/jobs" className="text-sm font-semibold text-indigo-600 hover:underline">
          ← Jobs
        </Link>
      </div>
      {error ? (
        <div className="mb-3 rounded-xl bg-red-50 px-4 py-3 text-sm text-red-700">
          {error}
          <button type="button" onClick={refresh} className="ml-3 font-semibold underline">
            Retry
          </button>
        </div>
      ) : null}
      <ActivityFeed
        lines={lines}
        onClear={() =>
          api
            .clearActivity()
            .then(() => setLines([]))
            .catch((e) => setError(e instanceof Error ? e.message : "Clear failed"))
        }
      />
    </div>
  );
}
