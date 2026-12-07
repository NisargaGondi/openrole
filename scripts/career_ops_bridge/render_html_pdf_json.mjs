#!/usr/bin/env node
/**
 * OpenRole-owned HTML→PDF renderer using Playwright from CAREER_OPS_ROOT.
 * Writes ONLY to --out. Does NOT call career-ops updatePDFManifest / pdf-index.tsv.
 *
 * Usage:
 *   CAREER_OPS_ROOT=/path/to/career-ops node render_html_pdf_json.mjs \
 *     --html <file.html> --out <file.pdf> [--format letter|a4]
 */
import { pathToFileURL } from "node:url";
import path from "node:path";
import { readFileSync, existsSync, mkdirSync, writeFileSync, unlinkSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { randomUUID } from "node:crypto";

const root = (process.env.CAREER_OPS_ROOT || "").trim();
if (!root) {
  console.log(JSON.stringify({ ok: false, error: "CAREER_OPS_ROOT is not set" }));
  process.exit(2);
}

function parseArgs(argv) {
  let htmlPath = "";
  let outPath = "";
  let format = "Letter";
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--html" && argv[i + 1]) htmlPath = argv[++i];
    else if (a === "--out" && argv[i + 1]) outPath = argv[++i];
    else if (a === "--format" && argv[i + 1]) {
      const f = String(argv[++i]).toLowerCase();
      format = f === "a4" ? "A4" : "Letter";
    } else if (a === "--help" || a === "-h") return { help: true };
  }
  return { htmlPath, outPath, format };
}

const opts = parseArgs(process.argv.slice(2));
if (opts.help || !opts.htmlPath || !opts.outPath) {
  console.log(
    JSON.stringify({
      ok: false,
      error: "Usage: render_html_pdf_json.mjs --html <file> --out <file.pdf> [--format letter|a4]",
    }),
  );
  process.exit(opts.help ? 0 : 2);
}

if (!existsSync(opts.htmlPath)) {
  console.log(JSON.stringify({ ok: false, error: `HTML not found: ${opts.htmlPath}` }));
  process.exit(2);
}

mkdirSync(dirname(opts.outPath), { recursive: true });

async function loadChromium() {
  try {
    const mod = await import(
      pathToFileURL(path.join(root, "node_modules", "playwright", "index.mjs")).href
    );
    return mod.chromium;
  } catch {
    const mod = await import("playwright");
    return mod.chromium;
  }
}

try {
  let html = readFileSync(opts.htmlPath, "utf-8");
  // Optional ATS normalize from career-ops (read-only import).
  try {
    const genUrl = pathToFileURL(path.join(root, "generate-pdf.mjs")).href;
    const { normalizeTextForATS } = await import(genUrl);
    if (typeof normalizeTextForATS === "function") {
      const normalized = normalizeTextForATS(html);
      html = normalized.html ?? html;
    }
  } catch {
    // proceed without normalize
  }

  const baseDir = dirname(resolve(opts.outPath));
  const tmpHtmlPath = resolve(baseDir, `.openrole-render-${randomUUID()}.html`);
  writeFileSync(tmpHtmlPath, html, "utf-8");

  const chromium = await loadChromium();
  let browser = null;
  try {
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage();
    await page.goto(pathToFileURL(tmpHtmlPath).href, { waitUntil: "load" });
    await page.evaluate(() => document.fonts.ready).catch(() => {});
    const pdfBuffer = await page.pdf({
      printBackground: true,
      margin: { top: "0", right: "0", bottom: "0", left: "0" },
      preferCSSPageSize: true,
    });
    writeFileSync(opts.outPath, pdfBuffer);
    console.log(
      JSON.stringify({
        ok: true,
        outputPath: opts.outPath,
        pageCount: null,
        size: pdfBuffer.length,
        via: "openrole_bridge_playwright",
      }),
    );
  } finally {
    if (browser) await browser.close().catch(() => {});
    try {
      unlinkSync(tmpHtmlPath);
    } catch {
      /* ignore */
    }
  }
} catch (err) {
  console.log(JSON.stringify({ ok: false, error: err?.message || String(err) }));
  process.exitCode = 1;
}
