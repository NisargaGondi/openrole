#!/usr/bin/env node
/**
 * OpenRole-owned JSON wrapper around career-ops liveness (does NOT modify career-ops).
 *
 * Usage:
 *   CAREER_OPS_ROOT=/path/to/career-ops node check_liveness_json.mjs [--browser] <url> [url...]
 *
 * Prints one JSON object to stdout:
 *   { "ok": true, "results": [ { "url", "result", "reason", "code", "via" } ] }
 */
import { pathToFileURL } from "node:url";
import path from "node:path";

const root = (process.env.CAREER_OPS_ROOT || "").trim();
if (!root) {
  console.log(JSON.stringify({ ok: false, error: "CAREER_OPS_ROOT is not set" }));
  process.exit(2);
}

const args = process.argv.slice(2);
const useBrowser = args.includes("--browser");
const urls = args.filter((a) => a !== "--browser");
if (urls.length === 0) {
  console.log(
    JSON.stringify({
      ok: false,
      error: "Usage: check_liveness_json.mjs [--browser] <url> [url...]",
    }),
  );
  process.exit(2);
}

const apiUrl = pathToFileURL(path.join(root, "liveness-api.mjs")).href;
const { checkLivenessViaApi } = await import(apiUrl);

const results = [];
let browser = null;
let page = null;

async function ensureBrowser() {
  if (browser) return;
  const browserMod = pathToFileURL(path.join(root, "liveness-browser.mjs")).href;
  const { newLivenessPage, checkUrlLivenessWithFallback } = await import(browserMod);
  // Import after resolving career-ops root so playwright resolves from that package tree.
  const { chromium } = await import(
    pathToFileURL(path.join(root, "node_modules", "playwright", "index.mjs")).href
  ).catch(async () => {
    // Older playwright package layouts export via main.
    return import("playwright");
  });
  browser = await chromium.launch({ headless: true });
  page = await newLivenessPage(browser);
  return checkUrlLivenessWithFallback;
}

try {
  let checkUrlLivenessWithFallback = null;
  for (const url of urls) {
    const api = await checkLivenessViaApi(url);
    if (api && (api.result === "active" || api.result === "expired")) {
      results.push({
        url,
        result: api.result,
        reason: api.reason || "",
        code: api.code || "",
        via: "api",
      });
      continue;
    }
    if (!useBrowser) {
      results.push({
        url,
        result: "uncertain",
        reason: api?.reason || "api_inconclusive_browser_disabled",
        code: api?.code || "no_api",
        via: "api",
      });
      continue;
    }
    checkUrlLivenessWithFallback = checkUrlLivenessWithFallback || (await ensureBrowser());
    const browserResult = await checkUrlLivenessWithFallback(page, url, {});
    results.push({
      url,
      result: browserResult.result,
      reason: browserResult.reason || "",
      code: browserResult.code || "",
      via: "browser",
    });
  }
  console.log(JSON.stringify({ ok: true, results }));
} catch (err) {
  console.log(
    JSON.stringify({
      ok: false,
      error: err?.message || String(err),
      results,
    }),
  );
  process.exitCode = 1;
} finally {
  if (browser) await browser.close().catch(() => {});
}
