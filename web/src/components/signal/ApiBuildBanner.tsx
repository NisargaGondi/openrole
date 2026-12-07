"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { api, type ApiHealth } from "@/lib/api";

const POLL_MS = 60_000;

/**
 * Says when the API is serving older code than what's on disk (or is down),
 * and restarts it in one click when nothing is running.
 */
export function ApiBuildBanner() {
  const [health, setHealth] = useState<ApiHealth | null>(null);
  const [down, setDown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const startedPid = useRef<number | null>(null);

  const check = useCallback(async () => {
    try {
      const h = await api.health();
      setHealth(h);
      setDown(false);
      return h;
    } catch {
      setDown(true);
      return null;
    }
  }, []);

  useEffect(() => {
    void check();
    const id = window.setInterval(() => void check(), POLL_MS);
    return () => window.clearInterval(id);
  }, [check]);

  const restart = async () => {
    setBusy(true);
    setNote("Restarting…");
    startedPid.current = health?.build?.pid ?? null;
    try {
      await api.restartApi();
    } catch (e) {
      setNote(e instanceof Error ? e.message : String(e));
      setBusy(false);
      return;
    }
    for (let i = 0; i < 30; i += 1) {
      await new Promise((r) => window.setTimeout(r, 1000));
      const h = await check();
      if (h?.build && h.build.pid !== startedPid.current) {
        window.location.reload();
        return;
      }
    }
    setNote("The API did not come back. Run: bash scripts/start_api_daemon.sh (log: /tmp/openrole-api.log)");
    setBusy(false);
  };

  const build = health?.build;
  if (!down && !build?.stale && !note) return null;

  return (
    <div className="mx-2 mb-1 flex flex-wrap items-center gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs text-amber-900 md:mx-3 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200">
      {down ? (
        <span>
          The OpenRole API isn&apos;t answering. Start it with <code>bash scripts/start_api_daemon.sh</code>.
        </span>
      ) : build?.stale ? (
        <span title={build.changed_files.join("\n")}>
          The API is running older code: {build.changed_count} file{build.changed_count === 1 ? "" : "s"} changed
          since it started{build.changed_files[0] ? ` (${build.changed_files[0]}${build.changed_count > 1 ? ", …" : ""})` : ""}.
          Restart to load the changes.
        </span>
      ) : null}
      {build?.stale && !down ? (
        <button
          type="button"
          disabled={busy}
          onClick={() => void restart()}
          className="inline-flex items-center gap-1 rounded-full border border-amber-400 px-2 py-0.5 font-medium hover:bg-amber-100 disabled:opacity-60 dark:hover:bg-amber-500/20"
        >
          <RefreshCw className={busy ? "h-3 w-3 animate-spin" : "h-3 w-3"} /> Restart API
        </button>
      ) : null}
      {note ? <span className="text-amber-800 dark:text-amber-300">{note}</span> : null}
    </div>
  );
}
