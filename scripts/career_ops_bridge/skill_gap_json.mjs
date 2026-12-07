#!/usr/bin/env node
/**
 * OpenRole-owned JSON wrapper around career-ops jd-skill-gap (does NOT modify career-ops).
 *
 * Usage:
 *   CAREER_OPS_ROOT=/path/to/career-ops node skill_gap_json.mjs --jd <file> --cv <file>
 *   CAREER_OPS_ROOT=... node skill_gap_json.mjs --jd <file> --cv <file> --summary
 *
 * Prints one JSON object to stdout:
 *   { "ok": true, "existing": [], "supportedByResume": [], "gap": [],
 *     "jd_skills": [], "diagnosis": null | { reason, message } }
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
  let jdPath = "";
  let cvPath = "";
  let summary = false;
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--jd" && argv[i + 1]) jdPath = argv[++i];
    else if (a === "--cv" && argv[i + 1]) cvPath = argv[++i];
    else if (a === "--summary") summary = true;
    else if (a === "--help" || a === "-h") {
      return { help: true };
    }
  }
  return { jdPath, cvPath, summary };
}

const opts = parseArgs(process.argv.slice(2));
if (opts.help || !opts.jdPath || !opts.cvPath) {
  console.log(
    JSON.stringify({
      ok: false,
      error: "Usage: skill_gap_json.mjs --jd <file> --cv <file> [--summary]",
    }),
  );
  process.exit(opts.help ? 0 : 2);
}

if (!existsSync(opts.jdPath) || !existsSync(opts.cvPath)) {
  console.log(
    JSON.stringify({
      ok: false,
      error: `Missing file(s): jd=${opts.jdPath} cv=${opts.cvPath}`,
    }),
  );
  process.exit(2);
}

try {
  const modUrl = pathToFileURL(path.join(root, "jd-skill-gap.mjs")).href;
  const { extractJdSkills, classifySkillGaps, diagnoseExtraction } = await import(modUrl);
  const jdText = readFileSync(opts.jdPath, "utf-8");
  const cvText = readFileSync(opts.cvPath, "utf-8");
  const jdSkills = extractJdSkills(jdText);
  const result = classifySkillGaps(jdSkills, cvText);
  const diagnosis = diagnoseExtraction(jdText, jdSkills);
  console.log(
    JSON.stringify({
      ok: true,
      existing: result.existing || [],
      supportedByResume: result.supportedByResume || [],
      gap: result.gap || [],
      jd_skills: jdSkills,
      diagnosis,
      summary: Boolean(opts.summary),
    }),
  );
} catch (err) {
  console.log(JSON.stringify({ ok: false, error: err?.message || String(err) }));
  process.exitCode = 1;
}
