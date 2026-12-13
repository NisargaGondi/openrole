"use client";

import { useCallback, useState } from "react";
import { cn } from "@/lib/utils";

type Props = {
  domain?: string | null;
  company?: string | null;
  size?: number;
  className?: string;
  circular?: boolean;
};

/**
 * Google's favicon service answers unknown domains with a 16px globe (and a
 * status the <img> can't see), so anything that small counts as "no logo".
 * DuckDuckGo's fallback does the same with a grey placeholder, so it is not used.
 */
const MIN_LOGO_PX = 17;

function logoSrc(domain: string, size: number): string {
  return `https://www.google.com/s2/favicons?domain=${encodeURIComponent(domain)}&sz=${size > 32 ? 128 : 64}`;
}

function initials(company: string | null | undefined): string {
  const words = (company ?? "")
    .replace(/[^\p{L}\p{N}\s]/gu, " ")
    .split(/\s+/)
    .filter(Boolean);
  if (!words.length) return "?";
  const letters = words.length > 1 ? words[0][0] + words[1][0] : words[0][0];
  return letters.toUpperCase();
}

function radiusFor(size: number, circular: boolean): string {
  if (circular) return "rounded-full";
  if (size <= 32) return "rounded-lg";
  if (size <= 48) return "rounded-xl";
  return "rounded-2xl";
}

/** Company favicon on a white tile, or a quiet monogram while it loads and when there is none. */
export function CompanyLogo({ domain, company, size = 56, className, circular = false }: Props) {
  type LogoState = { domain: string | null; status: "loading" | "ok" | "missing" };
  const [state, setState] = useState<LogoState>({
    domain: domain ?? null,
    status: domain ? "loading" : "missing",
  });
  // Reset when the domain changes (same component reused for another company).
  const current: LogoState =
    state.domain === (domain ?? null) ? state : { domain: domain ?? null, status: domain ? "loading" : "missing" };
  if (current !== state) setState(current);

  const check = useCallback(
    (img: HTMLImageElement | null) => {
      if (!img || !img.complete) return;
      setState((s) =>
        s.domain !== (domain ?? null) || s.status !== "loading"
          ? s
          : { ...s, status: img.naturalWidth >= MIN_LOGO_PX ? "ok" : "missing" },
      );
    },
    [domain],
  );

  const showImage = Boolean(domain) && current.status !== "missing";
  const label = company?.trim() || "Company";

  return (
    <span
      role="img"
      aria-label={`${label} logo`}
      title={company ?? undefined}
      className={cn(
        "relative inline-flex shrink-0 items-center justify-center overflow-hidden font-semibold",
        current.status === "ok"
          ? "bg-white ring-1 ring-black/5 dark:ring-white/10"
          : "bg-slate-100 text-slate-500 ring-1 ring-slate-200/80 dark:bg-white/[0.06] dark:text-slate-300 dark:ring-white/10",
        radiusFor(size, circular),
        className,
      )}
      style={{ width: size, height: size, fontSize: Math.round(size * 0.36) }}
    >
      {current.status !== "ok" ? <span aria-hidden>{initials(company)}</span> : null}
      {showImage ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          ref={check}
          src={logoSrc(domain!, size)}
          alt=""
          width={size}
          height={size}
          loading="lazy"
          decoding="async"
          className={cn(
            "absolute inset-0 h-full w-full object-contain transition-opacity",
            size <= 32 ? "p-1" : "p-1.5",
            current.status === "ok" ? "opacity-100" : "opacity-0",
          )}
          onLoad={(e) => {
            const ok = e.currentTarget.naturalWidth >= MIN_LOGO_PX;
            setState((s) => (s.domain === (domain ?? null) ? { ...s, status: ok ? "ok" : "missing" } : s));
          }}
          onError={() =>
            setState((s) => (s.domain === (domain ?? null) ? { ...s, status: "missing" } : s))
          }
        />
      ) : null}
    </span>
  );
}
