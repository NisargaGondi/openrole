import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";

/*
 * Design rules shared by every page (keep new UI consistent with these):
 * - Controls (buttons, inputs, selects) are rounded-lg; chips/badges rounded-full; cards rounded-2xl.
 * - Sizes: sm h-7 / md h-8 / lg h-9. Body text-sm, secondary text-xs, smallest text-[11px] (badges 10px).
 * - Sentence case everywhere. No ALL-CAPS labels except SectionKicker, no glyphs (✓ ✕ ⚠ →) or emoji in labels.
 * - Use <Select>/<FilterMenu> from FilterControls instead of native <select>.
 * - Every colour needs a dark: counterpart; dark: follows the in-app theme (.dark on <html>).
 */

const BUTTON_VARIANTS = {
  primary:
    "bg-gradient-to-br from-[#0b7ea8] to-[#2f9b78] text-white shadow-sm shadow-sky-900/20 hover:brightness-110",
  secondary:
    "border border-slate-200/80 bg-white/60 text-slate-700 hover:border-slate-300 hover:bg-white/90 dark:border-white/10 dark:bg-white/[0.04] dark:text-slate-200 dark:hover:border-white/20 dark:hover:bg-white/[0.08]",
  ghost:
    "text-slate-600 hover:bg-slate-100/80 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-white/[0.06] dark:hover:text-white",
  subtle: "bg-sky-500/10 text-sky-700 hover:bg-sky-500/15 dark:text-sky-300 dark:hover:bg-sky-500/20",
  danger:
    "border border-rose-300/70 text-rose-700 hover:bg-rose-50 dark:border-rose-500/30 dark:text-rose-300 dark:hover:bg-rose-500/10",
} as const;

const BUTTON_SIZES = {
  sm: "h-7 gap-1 px-2.5 text-[11px]",
  md: "h-8 gap-1.5 px-3 text-xs",
  lg: "h-9 gap-2 px-4 text-sm",
} as const;

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: keyof typeof BUTTON_VARIANTS;
  size?: keyof typeof BUTTON_SIZES;
  /** Shows a spinner and disables the button. */
  loading?: boolean;
  /** Leading icon (lucide). Hidden while loading. */
  icon?: ReactNode;
};

/** The one button. Variants: primary (one per view), secondary, ghost, subtle, danger. */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "md", loading = false, icon, className, children, disabled, type, ...props },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type ?? "button"}
      disabled={disabled || loading}
      className={cn(
        "inline-flex shrink-0 items-center justify-center whitespace-nowrap rounded-lg font-semibold outline-none transition",
        "focus-visible:ring-2 focus-visible:ring-sky-500/40 disabled:cursor-not-allowed disabled:opacity-50",
        BUTTON_VARIANTS[variant],
        BUTTON_SIZES[size],
        className,
      )}
      {...props}
    >
      {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : icon}
      {children}
    </button>
  );
});

/** Square icon-only button. `label` is required (aria-label + tooltip). */
export const IconButton = forwardRef<
  HTMLButtonElement,
  Omit<ButtonHTMLAttributes<HTMLButtonElement>, "children"> & {
    label: string;
    icon: ReactNode;
    size?: "sm" | "md";
    tone?: "default" | "danger";
  }
>(function IconButton({ label, icon, size = "sm", tone = "default", className, type, ...props }, ref) {
  return (
    <button
      ref={ref}
      type={type ?? "button"}
      aria-label={label}
      title={label}
      className={cn(
        "inline-flex shrink-0 items-center justify-center rounded-lg outline-none transition",
        "focus-visible:ring-2 focus-visible:ring-sky-500/40 disabled:cursor-not-allowed disabled:opacity-40",
        size === "sm" ? "h-7 w-7" : "h-8 w-8",
        tone === "danger"
          ? "text-slate-400 hover:bg-rose-500/10 hover:text-rose-600 dark:hover:text-rose-300"
          : "text-slate-400 hover:bg-slate-100/80 hover:text-slate-700 dark:hover:bg-white/[0.06] dark:hover:text-slate-200",
        className,
      )}
      {...props}
    >
      {icon}
    </button>
  );
});

const BADGE_TONES = {
  neutral: "bg-slate-500/10 text-slate-600 dark:text-slate-300",
  info: "bg-sky-500/10 text-sky-700 dark:text-sky-300",
  success: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  warn: "bg-amber-500/10 text-amber-700 dark:text-amber-300",
  danger: "bg-rose-500/10 text-rose-700 dark:text-rose-300",
  violet: "bg-violet-500/10 text-violet-700 dark:text-violet-300",
} as const;

/**
 * Small status tag. Sentence case; keep the text to one or two words.
 * Use `wrap` for longer phrases (keywords, skills): the text wraps inside the chip
 * instead of running past the edge of its card.
 */
export function Badge({
  tone = "neutral",
  icon,
  title,
  wrap = false,
  className,
  children,
}: {
  tone?: keyof typeof BADGE_TONES;
  icon?: ReactNode;
  title?: string;
  wrap?: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex h-5 shrink-0 items-center gap-1 whitespace-nowrap rounded-full px-2 text-[10px] font-semibold",
        BADGE_TONES[tone],
        wrap && "h-auto min-h-5 max-w-full whitespace-normal break-words rounded-[10px] py-0.5 leading-snug",
        className,
      )}
    >
      {icon}
      {wrap ? <span className="min-w-0">{children}</span> : children}
    </span>
  );
}

/** Loading placeholder block. */
export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("animate-pulse rounded-md bg-slate-200/70 dark:bg-white/[0.06]", className)} />;
}

/** Centered empty / zero state: what is missing and the one thing to do next. */
export function EmptyState({
  icon,
  title,
  description,
  action,
  className,
}: {
  icon?: ReactNode;
  title: string;
  description?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-center justify-center px-4 py-10 text-center", className)}>
      {icon ? (
        <div className="mb-3 flex h-9 w-9 items-center justify-center rounded-xl bg-slate-500/10 text-slate-400">
          {icon}
        </div>
      ) : null}
      <p className="text-sm font-semibold text-heading">{title}</p>
      {description ? <p className="mt-1 max-w-xs text-xs text-muted">{description}</p> : null}
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}

/** Quiet page title block — use once per route (nav already names the tab). */
export function PageHeader({
  title,
  subtitle,
  actions,
  className,
}: {
  title: string;
  subtitle?: string;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <header
      className={cn(
        // Phones: actions wrap under the title instead of squeezing it into a narrow column.
        "glass-float flex shrink-0 flex-wrap items-start justify-between gap-x-3 gap-y-2 rounded-2xl px-3 py-2.5",
        className,
      )}
    >
      <div className="min-w-[12rem] flex-1">
        <h1 className="text-xl font-semibold tracking-tight text-heading">{title}</h1>
        {subtitle ? <p className="mt-0.5 text-xs text-muted">{subtitle}</p> : null}
      </div>
      {actions ? <div className="flex max-w-full flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  );
}

/** Standard glass section used on Analytics / Settings / Scout forms. */
export function SectionCard({
  title,
  description,
  children,
  className,
  tight,
  action,
  id,
}: {
  title?: string;
  description?: string;
  children: ReactNode;
  className?: string;
  tight?: boolean;
  action?: ReactNode;
  id?: string;
}) {
  return (
    <section id={id} className={cn("glass rounded-2xl scroll-mt-24", tight ? "p-4" : "p-5", className)}>
      {(title || action) && (
        <div className="mb-3 flex items-start justify-between gap-3">
          <div className="min-w-0">
            {title ? <h2 className="text-sm font-semibold text-heading">{title}</h2> : null}
            {description ? <p className="mt-0.5 text-xs text-muted">{description}</p> : null}
          </div>
          {action}
        </div>
      )}
      {children}
    </section>
  );
}

/** Nested group label inside a section (Sources, Filters, …). */
export function SectionKicker({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <p className={cn("text-[11px] font-semibold uppercase tracking-wide text-muted", className)}>
      {children}
    </p>
  );
}
