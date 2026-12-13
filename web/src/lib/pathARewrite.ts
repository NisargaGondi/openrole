"use client";

const POLL_MS = 2500;
const MAX_WAIT_MS = 20 * 60 * 1000;

export type PathARewritePollOutcome =
  | { status: "done"; strong?: number | null; updated?: number | null }
  | { status: "error"; error: string }
  | { status: "timeout" };

/** Poll until Path A rewrite finishes (server keeps running if the tab closes). */
export async function waitForPathARewrite(
  jobId: string,
  poll: () => Promise<{
    status: string;
    result?: { apply_resume?: { strongest?: { match_score?: number }; updated?: { match_score?: number } } };
    error?: string;
  }>,
): Promise<PathARewritePollOutcome> {
  const deadline = Date.now() + MAX_WAIT_MS;
  while (Date.now() < deadline) {
    const st = await poll();
    if (st.status === "done") {
      const pack = st.result?.apply_resume;
      return {
        status: "done",
        strong: pack?.strongest?.match_score ?? null,
        updated: pack?.updated?.match_score ?? null,
      };
    }
    if (st.status === "error") {
      return { status: "error", error: st.error || "Resume rewrite failed" };
    }
    if (st.status === "idle") {
      return { status: "error", error: "Rewrite stopped unexpectedly" };
    }
    await new Promise((r) => setTimeout(r, POLL_MS));
  }
  return { status: "timeout" };
}
