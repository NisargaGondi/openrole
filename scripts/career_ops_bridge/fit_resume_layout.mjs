#!/usr/bin/env node
/**
 * Post-render page-fit for onpage-ml resumes.
 *
 * Measures .page content height vs Letter usable height, then nudges
 * --fit-line-height / --fit-section-gap / --fit-item-gap so a 1-page CV
 * fills the page without overflowing to page 2.
 *
 * Usage:
 *   CAREER_OPS_ROOT=... node fit_resume_layout.mjs --html in.html [--out out.html]
 *
 * Prints JSON: { ok, lineHeight, sectionGapPx, itemGapPx, fillRatio, pagesEstimate, iterations }
 */
import { pathToFileURL } from "node:url";
import path from "node:path";
import { readFileSync, writeFileSync, existsSync } from "node:fs";

const root = (process.env.CAREER_OPS_ROOT || "").trim();

function parseArgs(argv) {
  let htmlPath = "";
  let outPath = "";
  let targetFill = 0.96;
  let minFill = 0.90;
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--html" && argv[i + 1]) htmlPath = argv[++i];
    else if (a === "--out" && argv[i + 1]) outPath = argv[++i];
    else if (a === "--target-fill" && argv[i + 1]) targetFill = Number(argv[++i]);
    else if (a === "--min-fill" && argv[i + 1]) minFill = Number(argv[++i]);
    else if (a === "--help" || a === "-h") return { help: true };
  }
  return { htmlPath, outPath: outPath || htmlPath, targetFill, minFill };
}

const opts = parseArgs(process.argv.slice(2));
if (opts.help || !opts.htmlPath) {
  console.log(
    JSON.stringify({
      ok: false,
      error: "Usage: fit_resume_layout.mjs --html <file.html> [--out <file.html>]",
    }),
  );
  process.exit(opts.help ? 0 : 2);
}
if (!existsSync(opts.htmlPath)) {
  console.log(JSON.stringify({ ok: false, error: `HTML not found: ${opts.htmlPath}` }));
  process.exit(2);
}

async function loadChromium() {
  if (root) {
    try {
      const mod = await import(
        pathToFileURL(path.join(root, "node_modules", "playwright", "index.mjs")).href
      );
      return mod.chromium;
    } catch {
      /* fall through */
    }
  }
  const mod = await import("playwright");
  return mod.chromium;
}

function applyFitVars(html, { lineHeight, sectionGapPx, itemGapPx }) {
  const override = `<style id="openrole-fit-override">
:root {
  --fit-line-height: ${lineHeight};
  --fit-section-gap: ${sectionGapPx}px;
  --fit-item-gap: ${itemGapPx}px;
}
body { line-height: ${lineHeight} !important; }
.section { margin-bottom: ${sectionGapPx}px !important; }
.edu-item, .job, .project { margin-bottom: ${itemGapPx}px !important; }
.job li, .project-bullets li, .edu-desc, .skill-item, .award-item {
  line-height: ${lineHeight} !important;
}
</style>`;

  // Replace prior override if re-fitting
  if (/id="openrole-fit-override"/.test(html)) {
    return html.replace(
      /<style id="openrole-fit-override">[\s\S]*?<\/style>/,
      override,
    );
  }
  if (/--fit-line-height\s*:/.test(html)) {
    html = html
      .replace(/--fit-line-height\s*:\s*[^;]+;/, `--fit-line-height: ${lineHeight};`)
      .replace(/--fit-section-gap\s*:\s*[^;]+;/, `--fit-section-gap: ${sectionGapPx}px;`)
      .replace(/--fit-item-gap\s*:\s*[^;]+;/, `--fit-item-gap: ${itemGapPx}px;`);
  }
  if (/<\/head>/i.test(html)) {
    return html.replace(/<\/head>/i, `${override}</head>`);
  }
  return override + html;
}

async function measure(page, html) {
  await page.setContent(html, { waitUntil: "load" });
  await page.evaluate(() => document.fonts.ready).catch(() => {});
  return page.evaluate(() => {
    const el = document.querySelector(".page") || document.body;
    const style = getComputedStyle(document.documentElement);
    // Letter 11in minus 0.25in top+bottom @page margins (@ 96 CSS px/in)
    const usablePx = (11 - 0.5) * 96;
    const height = Math.ceil(el.scrollHeight);
    return {
      contentHeightPx: height,
      usablePx,
      fillRatio: height / usablePx,
      pagesEstimate: Math.max(1, Math.ceil(height / usablePx)),
      lineHeight: parseFloat(style.getPropertyValue("--fit-line-height")) || 1.15,
      sectionGapPx: parseFloat(style.getPropertyValue("--fit-section-gap")) || 3,
      itemGapPx: parseFloat(style.getPropertyValue("--fit-item-gap")) || 3,
    };
  });
}

try {
  let html = readFileSync(opts.htmlPath, "utf-8");
  const chromium = await loadChromium();
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage();
  await page.setViewportSize({ width: 816, height: 1056 }); // Letter @ 96dpi

  let lineHeight = 1.15;
  let sectionGapPx = 3;
  let itemGapPx = 3;
  // Seed from existing vars if present
  const seed = html.match(/--fit-line-height\s*:\s*([\d.]+)/);
  if (seed) lineHeight = Number(seed[1]) || lineHeight;

  html = applyFitVars(html, { lineHeight, sectionGapPx, itemGapPx });
  let metrics = await measure(page, html);
  const iterations = [];
  iterations.push({ ...metrics, action: "seed" });

  // Overflow → tighten. Underfill → loosen. Cap iterations.
  for (let i = 0; i < 8; i++) {
    const { fillRatio } = metrics;
    let action = "done";
    if (fillRatio > 1.0) {
      // Overflowing — tighten
      lineHeight = Math.max(1.05, +(lineHeight - 0.03).toFixed(3));
      sectionGapPx = Math.max(1, sectionGapPx - 1);
      itemGapPx = Math.max(1, itemGapPx - 1);
      action = "tighten";
    } else if (fillRatio < opts.minFill) {
      // Large bottom gap — loosen toward target
      const bump = fillRatio < 0.85 ? 0.04 : 0.025;
      lineHeight = Math.min(1.42, +(lineHeight + bump).toFixed(3));
      sectionGapPx = Math.min(10, sectionGapPx + (fillRatio < 0.85 ? 2 : 1));
      itemGapPx = Math.min(8, itemGapPx + 1);
      action = "loosen";
    } else if (fillRatio < opts.targetFill && fillRatio >= opts.minFill) {
      // Close — fine nudge
      lineHeight = Math.min(1.38, +(lineHeight + 0.015).toFixed(3));
      if (sectionGapPx < 8) sectionGapPx += 1;
      action = "fine_loosen";
    } else {
      break;
    }

    html = applyFitVars(html, { lineHeight, sectionGapPx, itemGapPx });
    metrics = await measure(page, html);
    iterations.push({ ...metrics, action, lineHeight, sectionGapPx, itemGapPx });

    // If we overshot into overflow, back off once and stop
    if (metrics.fillRatio > 1.0 && action !== "tighten") {
      lineHeight = Math.max(1.05, +(lineHeight - 0.02).toFixed(3));
      sectionGapPx = Math.max(1, sectionGapPx - 1);
      itemGapPx = Math.max(1, itemGapPx - 1);
      html = applyFitVars(html, { lineHeight, sectionGapPx, itemGapPx });
      metrics = await measure(page, html);
      iterations.push({ ...metrics, action: "backoff", lineHeight, sectionGapPx, itemGapPx });
      break;
    }
    if (action === "done") break;
  }

  await browser.close();
  writeFileSync(opts.outPath, html, "utf-8");

  console.log(
    JSON.stringify({
      ok: true,
      outputPath: opts.outPath,
      fontFamily: "Times New Roman",
      fontSizePt: 10,
      lineHeight,
      sectionGapPx,
      itemGapPx,
      pageMarginIn: 0.25,
      fillRatio: +metrics.fillRatio.toFixed(4),
      contentHeightPx: metrics.contentHeightPx,
      usablePx: metrics.usablePx,
      pagesEstimate: metrics.pagesEstimate,
      iterations: iterations.length,
      history: iterations,
    }),
  );
} catch (err) {
  console.log(JSON.stringify({ ok: false, error: err?.message || String(err) }));
  process.exitCode = 1;
}
