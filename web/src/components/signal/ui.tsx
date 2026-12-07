import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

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
        "glass-float flex shrink-0 items-start justify-between gap-3 rounded-2xl px-3 py-2.5",
        className,
      )}
    >
      <div className="min-w-0">
        <h1 className="text-xl font-semibold tracking-tight text-heading">{title}</h1>
        {subtitle ? <p className="mt-0.5 text-xs text-muted">{subtitle}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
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
}: {
  title?: string;
  description?: string;
  children: ReactNode;
  className?: string;
  tight?: boolean;
  action?: ReactNode;
}) {
  return (
    <section className={cn("glass rounded-2xl", tight ? "p-4" : "p-5", className)}>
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
