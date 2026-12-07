#!/usr/bin/env node
/**
 * OpenRole-owned JSON wrapper around career-ops verify-cv-facts (does NOT modify career-ops).
 *
 * Usage:
 *   CAREER_OPS_ROOT=/path/to/career-ops node verify_facts_json.mjs \
 *     --target <generated.html|md|txt> --source <cv.md> [--source <other>]
 *
 * Prints one JSON object to stdout:
 *   { "ok": true, "verdict": "pass"|"warn"|"block", "invented": [], ... }
 */
import { pathToFileURL } from "node:url";
import path from "node:path";
import { readFileSync, existsSync } from "node:fs";

const root = (process.env.CAREER_OPS_ROOT || "").trim();
if (!root) {
  console.log(JSON.stringify({ ok: false, error: "CAREER_OPS_ROOT is not set" }));
  process.exit(2);
}

function parseArgs(argv) {
  const sourcePaths = [];
  let targetPath = "";
  let configPath = "";
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if ((a === "--target" || a === "--source" || a === "--config") && argv[i + 1]) {
      const val = argv[++i];
      if (a === "--target") targetPath = val;
      else if (a === "--source") sourcePaths.push(val);
      else configPath = val;
    } else if (a === "--help" || a === "-h") {
      return { help: true };
    } else if (!a.startsWith("--") && !targetPath) {
      targetPath = a;
    }
  }
  return { targetPath, sourcePaths, configPath };
}

const opts = parseArgs(process.argv.slice(2));
if (opts.help || !opts.targetPath || opts.sourcePaths.length === 0) {
  console.log(
    JSON.stringify({
      ok: false,
      error:
        "Usage: verify_facts_json.mjs --target <file> --source <cv> [--source <digest>] [--config <json>]",
    }),
  );
  process.exit(opts.help ? 0 : 2);
}

if (!existsSync(opts.targetPath)) {
  console.log(JSON.stringify({ ok: false, error: `Target not found: ${opts.targetPath}` }));
  process.exit(2);
}

try {
  const modUrl = pathToFileURL(path.join(root, "verify-cv-facts.mjs")).href;
  const { verifyFacts } = await import(modUrl);
  const targetText = readFileSync(opts.targetPath, "utf-8");
  const verifyOpts = {
    sourcePaths: opts.sourcePaths,
    cwd: process.cwd(),
  };
  if (opts.configPath) verifyOpts.configPath = opts.configPath;
  else {
    // Prefer career-ops default config when present; otherwise skip (empty allow lists).
    const defaultCfg = path.join(root, "config", "cv-facts.json");
    if (existsSync(defaultCfg)) verifyOpts.configPath = defaultCfg;
  }
  const result = verifyFacts(targetText, verifyOpts);
  console.log(
    JSON.stringify({
      ok: true,
      verdict: result.verdict,
      invented: result.invented || [],
      unsupportedFacts: result.unsupportedFacts || [],
      forbidden: result.forbidden || [],
      warnings: result.warnings || [],
    }),
  );
} catch (err) {
  console.log(JSON.stringify({ ok: false, error: err?.message || String(err) }));
  process.exitCode = 1;
}
