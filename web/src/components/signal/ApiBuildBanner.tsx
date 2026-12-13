"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Copy, RefreshCw, TriangleAlert } from "lucide-react";
import { api, type ApiHealth } from "@/lib/api";
import { Button } from "@/components/signal/ui";
import { cn } from "@/lib/utils";

const POLL_MS = 60_000;
const START_COMMAND = "bash scripts/start_api_daemon.sh";
const API_LOG = "/tmp/openrole-api.log";

/**
 * Says when the API is serving older code than what's on disk (or is down),
 * and restarts it in one click when nothing is running.
 */
export function ApiBuildBanner() {
  const [health, setHealth] = useState<ApiHealth | null>(null);
  const [down, setDown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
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
    setFailed(null);
    startedPid.current = health?.build?.pid ?? null;
    try {
      await api.restartApi();
    } catch (e) {
      setFailed(e instanceof Error ? e.message : String(e));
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
    setFailed("The server didn't come back after restarting.");
    setBusy(false);
  };

  const retry = async () => {
    setChecking(true);
    await check();
    setChecking(false);
  };

  const copyCommand = async () => {
    try {
      await navigator.clipboard.writeText(START_COMMAND);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard blocked: the command is in the button's tooltip */
    }
  };

  const build = health?.build;
  const stale = Boolean(build?.stale) && !down;
  if (!down && !stale && !failed && !busy) return null;

  const changed = build?.changed_files ?? [];
  const startHint = `Start command: ${START_COMMAND} (log: ${API_LOG})`;
  const copyButton = (
    <Button
      size="sm"
      variant="ghost"
      icon={<Copy className="h-3.5 w-3.5" />}
      onClick={() => void copyCommand()}
      title={startHint}
    >
      {copied ? "Copied" : "Copy start command"}
    </Button>
  );

  let message: string;
  let actions: React.ReactNode = null;
  if (down) {
    message = "Can't reach the OpenRole server. Start it, then this page reconnects on its own.";
    actions = (
      <>
        {copyButton}
        <Button
          size="sm"
          variant="secondary"
          loading={checking}
          icon={<RefreshCw className="h-3.5 w-3.5" />}
          onClick={() => void retry()}
        >
          Retry
        </Button>
      </>
    );
  } else if (busy) {
    message = "Restarting the server. The page reloads when it's back.";
  } else if (failed) {
    message = `${failed} Start it by hand to continue.`;
    actions = copyButton;
  } else {
    message = "The server is running an older version of OpenRole. Restart it to load your latest changes.";
    actions = (
      <Button
        size="sm"
        variant="secondary"
        icon={<RefreshCw className="h-3.5 w-3.5" />}
        onClick={() => void restart()}
      >
        Restart server
      </Button>
    );
  }

  const details =
    stale && changed.length
      ? `${build?.changed_count ?? changed.length} changed since it started:\n${changed.join("\n")}`
      : undefined;

  return (
    <div className="px-2 pt-2 md:px-3">
      <div
        role={down || failed ? "alert" : "status"}
        className={cn(
          "flex min-h-10 flex-wrap items-center gap-x-3 gap-y-1.5 rounded-xl border px-3 py-1.5 text-xs",
          "border-amber-500/30 bg-amber-50/90 text-amber-900 dark:bg-amber-500/10 dark:text-amber-100",
        )}
      >
        {busy ? (
          <RefreshCw className="h-3.5 w-3.5 shrink-0 animate-spin text-amber-600 dark:text-amber-400" aria-hidden />
        ) : (
          <TriangleAlert className="h-3.5 w-3.5 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden />
        )}
        <span className="min-w-0 flex-1" title={details}>
          {message}
        </span>
        {actions ? <div className="flex shrink-0 items-center gap-1.5">{actions}</div> : null}
      </div>
    </div>
  );
}
