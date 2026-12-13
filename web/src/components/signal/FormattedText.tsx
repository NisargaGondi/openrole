"use client";

/**
 * Readable rendering for job descriptions, generated reports and draft bodies.
 *
 * Understands light Markdown (headings, bullet / numbered / task lists, tables, quotes,
 * rules, bold, italics, inline code and links) as well as plain or HTML text scraped
 * from job boards, where lists and section headers often arrive on one line.
 * Everything renders as React nodes (no raw HTML is injected).
 */

import type { ReactNode } from "react";
import { Square, SquareCheck } from "lucide-react";
import { cn } from "@/lib/utils";

type Mode = "markdown" | "plain";

const HTML_RE = /<\/?(?:p|div|br|li|ul|ol|h[1-6]|span|strong|em|b|i|a|table|tr|td|th|section|article)\b[^>]*>/i;

const ENTITIES: Record<string, string> = {
  nbsp: " ",
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  rsquo: "’",
  lsquo: "‘",
  rdquo: "”",
  ldquo: "“",
  mdash: "—",
  ndash: "–",
  hellip: "…",
  bull: "•",
  middot: "·",
};

function decodeEntities(text: string): string {
  return text.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (match, code: string) => {
    if (code[0] === "#") {
      const hex = code[1]?.toLowerCase() === "x";
      const n = parseInt(code.slice(hex ? 2 : 1), hex ? 16 : 10);
      return Number.isFinite(n) && n > 0 && n < 0x110000 ? String.fromCodePoint(n) : match;
    }
    return ENTITIES[code.toLowerCase()] ?? match;
  });
}

function htmlToText(html: string): string {
  return decodeEntities(
    html
      .replace(/<(script|style)[^>]*>[\s\S]*?<\/\1>/gi, "")
      .replace(/<br\s*\/?>/gi, "\n")
      .replace(/<hr\s*\/?>/gi, "\n\n---\n\n")
      .replace(/<h([1-6])[^>]*>\s*/gi, (_m, level: string) => `\n\n${"#".repeat(Math.min(Number(level), 3))} `)
      .replace(/\s*<\/h[1-6]>/gi, "\n\n")
      .replace(/<li[^>]*>\s*/gi, "\n- ")
      .replace(/<\/li>/gi, "\n")
      .replace(/<\/?(?:ul|ol)[^>]*>/gi, "\n")
      .replace(/<(strong|b)(?:\s[^>]*)?>\s*/gi, "**")
      .replace(/\s*<\/(strong|b)>/gi, "**")
      .replace(/<\/(p|div|section|article|tr|table)>/gi, "\n\n")
      .replace(/<[^>]+>/g, "")
      // Truncated payloads can end mid-tag.
      .replace(/<[^>]*$/, ""),
  )
    .replace(/\*\*\s*\*\*/g, "")
    .replace(/[ \t]+\n/g, "\n")
    .replace(/\n[ \t]+/g, "\n")
    .replace(/\n{3,}/g, "\n\n");
}

function looksLikeMarkdown(text: string): boolean {
  return (
    /^\s{0,3}#{1,6}\s+\S/m.test(text) ||
    /\*\*[^*\n]+\*\*/.test(text) ||
    /^\s*\|.+\|\s*$/m.test(text) ||
    /^\s*[-*]\s+\[[ xX]\]\s/m.test(text) ||
    /\[[^\]\n]+\]\((?:https?:|mailto:)/.test(text)
  );
}

/** Scraped plain text: inline bullets, numbered items and section headers onto their own lines. */
function plainHeuristics(text: string): string {
  return text
    .replace(/([.!?])\s+(?=[•●▪-]\s)/g, "$1\n")
    .replace(/\s([•●▪-]\s+)/g, "\n$1")
    .replace(/\s(\d+[.)]\s+)/g, "\n$1")
    .replace(
      /\s+(Responsibilities|Requirements|Qualifications|About (?:the role|us)|What you'll do|Who you are|Benefits|Nice to have|Must have|Preferred|Skills|Experience):\s*/gi,
      "\n\n$1:\n",
    );
}

function prepare(raw: string): { text: string; mode: Mode } {
  let text = raw.replace(/\r\n?/g, "\n").replace(/\t/g, "  ").trim();
  if (!text) return { text: "", mode: "plain" };
  if (HTML_RE.test(text)) {
    // Structure is explicit once tags become line breaks and list markers.
    return { text: htmlToText(text).trim(), mode: "markdown" };
  }
  text = decodeEntities(text);
  if (looksLikeMarkdown(text)) return { text, mode: "markdown" };
  return { text: plainHeuristics(text).trim(), mode: "plain" };
}

// ---------------------------------------------------------------- blocks

type ListItem = {
  text: string;
  indent: number;
  ordered: boolean;
  num?: number;
  task?: "open" | "done";
  children: ListItem[];
};

type Block =
  | { kind: "heading"; level: 1 | 2 | 3; text: string }
  | { kind: "label"; text: string }
  | { kind: "rule" }
  | { kind: "list"; items: ListItem[] }
  | { kind: "table"; header: string[] | null; rows: string[][] }
  | { kind: "quote"; lines: string[] }
  | { kind: "para"; lines: string[] };

const ITEM_RE = /^(\s*)([-*+•●▪◦‣]|\d+[.)])\s+(.*)$/;
const LABEL_RE = /^[A-Za-z][\w /&'’(),-]{1,60}:$/;

function splitRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((cell) => cell.trim());
}

function nestItems(flat: ListItem[]): ListItem[] {
  const root: ListItem[] = [];
  const stack: ListItem[] = [];
  for (const item of flat) {
    while (stack.length && stack[stack.length - 1].indent >= item.indent) stack.pop();
    if (stack.length) stack[stack.length - 1].children.push(item);
    else root.push(item);
    stack.push(item);
  }
  return root;
}

function parseBlocks(text: string): Block[] {
  const blocks: Block[] = [];
  let para: string[] = [];
  let list: ListItem[] | null = null;
  let table: { header: string[] | null; rows: string[][] } | null = null;
  let quote: string[] | null = null;

  const flush = () => {
    if (para.length) {
      blocks.push(
        para.length === 1 && LABEL_RE.test(para[0])
          ? { kind: "label", text: para[0] }
          : { kind: "para", lines: para },
      );
      para = [];
    }
    if (list) {
      blocks.push({ kind: "list", items: nestItems(list) });
      list = null;
    }
    if (table) {
      blocks.push({ kind: "table", header: table.header, rows: table.rows });
      table = null;
    }
    if (quote) {
      blocks.push({ kind: "quote", lines: quote });
      quote = null;
    }
  };

  for (const raw of text.split("\n")) {
    const line = raw.replace(/\s+$/, "");
    if (!line.trim()) {
      flush();
      continue;
    }

    const heading = /^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$/.exec(line);
    if (heading) {
      flush();
      blocks.push({ kind: "heading", level: Math.min(3, heading[1].length) as 1 | 2 | 3, text: heading[2] });
      continue;
    }

    if (/^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/.test(line)) {
      flush();
      blocks.push({ kind: "rule" });
      continue;
    }

    if (/^\s*\|.*\|\s*$/.test(line)) {
      if (!table) {
        flush();
        table = { header: null, rows: [] };
      }
      const cells = splitRow(line);
      if (cells.every((cell) => /^:?-{2,}:?$/.test(cell))) {
        if (table.rows.length === 1 && !table.header) table.header = table.rows.pop() ?? null;
        continue;
      }
      table.rows.push(cells);
      continue;
    }

    const item = ITEM_RE.exec(line);
    if (item) {
      if (!list) {
        flush();
        list = [];
      }
      const ordered = /^\d/.test(item[2]);
      let body = item[3];
      let task: ListItem["task"];
      const box = /^\[( |x|X)\]\s+(.*)$/.exec(body);
      if (box) {
        task = box[1] === " " ? "open" : "done";
        body = box[2];
      }
      list.push({
        text: body,
        indent: item[1].length,
        ordered,
        num: ordered ? parseInt(item[2], 10) : undefined,
        task,
        children: [],
      });
      continue;
    }

    const quoted = /^\s*>\s?(.*)$/.exec(line);
    if (quoted) {
      if (!quote) {
        flush();
        quote = [];
      }
      quote.push(quoted[1]);
      continue;
    }

    // An indented line right after a list item continues that item.
    if (list && /^\s{2,}\S/.test(raw)) {
      const items: ListItem[] = list;
      items[items.length - 1].text += ` ${line.trim()}`;
      continue;
    }

    if (list || table || quote) flush();
    para.push(line.trim());
  }
  flush();
  return blocks;
}

/** Long single-line paragraphs (common in scraped text) are regrouped into short paragraphs. */
function chunkSentences(text: string): string[] {
  const sentences = text.match(/[^.!?]+[.!?]+(?:\s|$)|[^.!?]+$/g) ?? [text];
  const chunks: string[] = [];
  let current = "";
  for (const sentence of sentences) {
    const next = current ? `${current} ${sentence.trim()}` : sentence.trim();
    if (current && next.length > 300) {
      chunks.push(current);
      current = sentence.trim();
    } else {
      current = next;
    }
  }
  if (current) chunks.push(current);
  return chunks;
}

// ---------------------------------------------------------------- inline

const INLINE_RE = new RegExp(
  [
    "`([^`\\n]+)`",
    "\\*\\*(?=\\S)([^*\\n]+?)(?<=\\S)\\*\\*",
    "__(?=\\S)([^_\\n]+?)(?<=\\S)__",
    "\\[([^\\]\\n]+)\\]\\(((?:https?:\\/\\/|mailto:)[^)\\s]+)\\)",
    "(https?:\\/\\/[^\\s<>()\\[\\]]*[^\\s<>()\\[\\].,;:!?'\"])",
    "(?<![\\w*])\\*(?=\\S)([^*\\n]+?)(?<=\\S)\\*(?![\\w*])",
    "(?<!\\w)_(?=\\S)([^_\\n]+?)(?<=\\S)_(?!\\w)",
  ].join("|"),
  "g",
);

function InlineLink({ href, children, breakAll }: { href: string; children: ReactNode; breakAll?: boolean }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer noopener"
      className={cn(
        "rounded-sm font-medium text-sky-700 underline decoration-sky-700/30 underline-offset-2 outline-none transition-colors",
        "hover:decoration-current focus-visible:ring-2 focus-visible:ring-sky-500/40",
        "dark:text-sky-300 dark:decoration-sky-300/30",
        breakAll && "break-all",
      )}
    >
      {children}
    </a>
  );
}

function renderInline(text: string, depth = 0): ReactNode[] {
  const out: ReactNode[] = [];
  const re = new RegExp(INLINE_RE.source, "g");
  let last = 0;
  let key = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const k = `${depth}-${key++}`;
    const nested = (inner: string) => (depth < 3 ? renderInline(inner, depth + 1) : inner);
    if (m[1] != null) {
      out.push(
        <code key={k} className="rounded bg-slate-500/10 px-1 py-px font-mono text-[0.85em] text-heading">
          {m[1]}
        </code>,
      );
    } else if (m[2] != null || m[3] != null) {
      out.push(
        <strong key={k} className="font-semibold text-heading">
          {nested(m[2] ?? m[3])}
        </strong>,
      );
    } else if (m[4] != null && m[5] != null) {
      out.push(
        <InlineLink key={k} href={m[5]}>
          {nested(m[4])}
        </InlineLink>,
      );
    } else if (m[6] != null) {
      out.push(
        <InlineLink key={k} href={m[6]} breakAll>
          {m[6]}
        </InlineLink>,
      );
    } else if (m[7] != null || m[8] != null) {
      out.push(<em key={k}>{nested(m[7] ?? m[8])}</em>);
    }
    last = re.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

// ---------------------------------------------------------------- render

function ListView({ items, depth }: { items: ListItem[]; depth: number }) {
  const ordered = items[0]?.ordered ?? false;
  const Tag = ordered ? "ol" : "ul";
  return (
    <Tag
      className={cn(
        "formatted-list space-y-1.5 pl-5",
        depth === 0 ? "my-2.5" : "mt-1.5",
        ordered ? "list-decimal" : depth > 0 ? "list-[circle]" : "list-disc",
      )}
    >
      {items.map((item, i) => {
        const children = item.children.length ? <ListView items={item.children} depth={depth + 1} /> : null;
        if (item.task) {
          const Icon = item.task === "done" ? SquareCheck : Square;
          return (
            <li key={i} className="-ml-5 list-none">
              <div className="flex gap-2">
                <Icon
                  aria-label={item.task === "done" ? "Done" : "To do"}
                  className={cn(
                    "mt-[3px] h-3.5 w-3.5 shrink-0",
                    item.task === "done" ? "text-emerald-600 dark:text-emerald-400" : "text-slate-400",
                  )}
                />
                <span className="min-w-0">{renderInline(item.text)}</span>
              </div>
              {children}
            </li>
          );
        }
        return (
          <li key={i} value={ordered && item.ordered ? item.num : undefined} className="pl-0.5">
            {renderInline(item.text)}
            {children}
          </li>
        );
      })}
    </Tag>
  );
}

function renderBlock(block: Block, i: number, mode: Mode): ReactNode {
  switch (block.kind) {
    case "heading": {
      if (block.level === 1) {
        return (
          <h3 key={i} className="mb-2 mt-6 text-base font-semibold leading-snug text-heading first:mt-0">
            {renderInline(block.text)}
          </h3>
        );
      }
      if (block.level === 2) {
        return (
          <h4 key={i} className="mb-1.5 mt-5 text-sm font-semibold leading-snug text-heading first:mt-0">
            {renderInline(block.text)}
          </h4>
        );
      }
      return (
        <h5 key={i} className="mb-1 mt-4 text-sm font-medium leading-snug text-heading first:mt-0">
          {renderInline(block.text)}
        </h5>
      );
    }
    case "label":
      return (
        <p key={i} className="formatted-heading mb-1 mt-4 text-sm font-semibold text-heading first:mt-0">
          {renderInline(block.text)}
        </p>
      );
    case "rule":
      return <hr key={i} className="my-4 border-t border-slate-200/70 dark:border-white/10" />;
    case "list":
      return <ListView key={i} items={block.items} depth={0} />;
    case "table":
      return (
        <div key={i} className="my-3 overflow-x-auto rounded-xl border border-slate-200/70 dark:border-white/10">
          <table className="w-full border-collapse text-left text-xs leading-relaxed">
            {block.header ? (
              <thead className="bg-slate-500/[0.06]">
                <tr>
                  {block.header.map((cell, c) => (
                    <th key={c} scope="col" className="px-3 py-2 font-semibold text-heading">
                      {renderInline(cell)}
                    </th>
                  ))}
                </tr>
              </thead>
            ) : null}
            <tbody className="divide-y divide-slate-200/70 dark:divide-white/10">
              {block.rows.map((row, r) => (
                <tr key={r}>
                  {row.map((cell, c) => (
                    <td key={c} className="px-3 py-2 align-top">
                      {renderInline(cell)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    case "quote":
      return (
        <blockquote key={i} className="my-2.5 border-l-2 border-slate-300/80 pl-3 text-muted dark:border-white/15">
          {block.lines.map((line, j) => (
            <p key={j}>{renderInline(line)}</p>
          ))}
        </blockquote>
      );
    case "para": {
      if (block.lines.length > 1) {
        return (
          <div key={i} className="formatted-block my-2.5 space-y-1">
            {block.lines.map((line, j) => (
              <p key={j}>{renderInline(line)}</p>
            ))}
          </div>
        );
      }
      const line = block.lines[0];
      if (mode === "plain" && line.length > 320) {
        return (
          <div key={i} className="formatted-block my-2.5 space-y-2.5">
            {chunkSentences(line).map((chunk, j) => (
              <p key={j}>{renderInline(chunk)}</p>
            ))}
          </div>
        );
      }
      return (
        <p key={i} className="formatted-block my-2.5">
          {renderInline(line)}
        </p>
      );
    }
  }
}

type Props = {
  text: string | null | undefined;
  className?: string;
  /** Max height in rem; extra content is hidden. */
  clamp?: number;
};

export function FormattedText({ text, className, clamp }: Props) {
  if (!text?.trim()) return null;
  const { text: prepared, mode } = prepare(text);
  if (!prepared) return null;
  const blocks = parseBlocks(prepared);

  return (
    <div
      className={cn(
        "formatted-text max-w-[75ch] break-words text-sm leading-relaxed text-body [&>*:first-child]:mt-0 [&>*:last-child]:mb-0",
        className,
      )}
      style={clamp ? { maxHeight: `${clamp}rem`, overflow: "hidden" } : undefined}
    >
      {blocks.map((block, i) => renderBlock(block, i, mode))}
    </div>
  );
}

export function normalizeDescription(raw: string | null | undefined): string {
  if (!raw) return "";
  return prepare(raw).text;
}

// ---------------------------------------------------------------- shared copy helpers

/** "filled_pending_review" / "worth-it" → "Filled pending review" / "Worth it". */
export function humanizeKey(raw: string | null | undefined): string {
  const text = (raw ?? "").replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim();
  if (!text) return "";
  return text.charAt(0).toUpperCase() + text.slice(1).toLowerCase();
}

function parseDate(iso: string): Date | null {
  const dateOnly = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso.trim());
  // Date-only strings are calendar days: parse them in local time so they don't shift a day.
  const d = dateOnly
    ? new Date(Number(dateOnly[1]), Number(dateOnly[2]) - 1, Number(dateOnly[3]))
    : new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** "Sep 14" (adds the year when it is not this year). */
export function formatDay(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = parseDate(iso);
  if (!d) return iso;
  return d.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}),
  });
}

/** "Dec 12, 7:20 PM" (adds the year when it is not this year). */
export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = parseDate(iso);
  if (!d) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}),
  });
}
