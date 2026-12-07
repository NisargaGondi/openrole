"use client";

import { useEffect, useState } from "react";
import { ResizableCard } from "@/components/signal/ResizableCard";
import { api } from "@/lib/api";

export function ScoutHistoryPanel() {
  const [runs, setRuns] = useState<Record<string, unknown>[]>([]);

  useEffect(() => {
    api.scoutHistory().then((r) => setRuns(r.runs.slice(0, 6))).catch(() => setRuns([]));
  }, []);

  return (
    <ResizableCard storageKey="scout-history" fill minHeight={140} className="min-h-0 flex-1">
      <div className="glass flex h-full min-h-0 flex-1 flex-col rounded-2xl p-4">
        <h3 className="mb-1 text-sm font-bold text-slate-800 dark:text-white">Recent scout runs</h3>
        <p className="mb-3 text-[11px] text-slate-500">Last discoveries from job boards & ATS</p>
        <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
          {!runs.length ? (
            <p className="py-4 text-center text-xs text-slate-400">
              No scout runs yet — your history appears here.
            </p>
          ) : (
            runs.map((run, i) => {
              const when = String(run.finished_at || run.logged_at || "").slice(0, 10);
              const ingested = Number(run.ingested_new ?? 0);
              const scanned = Number(run.discovered ?? run.scanned ?? 0);
              return (
                <div key={i} className="glass-nested rounded-2xl px-3 py-2">
                  <p className="text-[11px] font-bold text-slate-800 dark:text-slate-100">
                    {when || "Recent run"}
                  </p>
                  <p className="text-[10px] text-slate-500">
                    +{ingested} new · {scanned} scanned
                  </p>
                </div>
              );
            })
          )}
        </div>
      </div>
    </ResizableCard>
  );
}
