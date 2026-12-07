"use client";

/**
 * Legacy free-form resizer — kept as a thin pass-through.
 * Layout resizing now uses SplitGroup/SplitPanel (react-resizable-panels)
 * so siblings share space and never escape the viewport.
 */
export function ResizableCard({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
  storageKey?: string;
  minWidth?: number;
  minHeight?: number;
  maxWidth?: number;
  maxHeight?: number;
  fill?: boolean;
  style?: React.CSSProperties;
}) {
  return <div className={className}>{children}</div>;
}
