"use client";

/**
 * Shared dropdowns and chips. Use these instead of native <select>:
 *   <Select>      single choice (stage pickers, artifact switcher, sort, settings)
 *   <FilterMenu>  multi or single choice with a "Label: value" trigger (list filters)
 *   <FilterChip>  on/off toggle; several can be on at once
 * Menus render in a portal with fixed positioning, so they are never clipped by
 * overflow-hidden panels or scroll containers, and flip upwards near the bottom.
 */

import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";

export type FilterOption = {
  value: string;
  label: string;
  /** Second, quieter line under the label. */
  hint?: string;
  /** Colour dot before the label (hex, e.g. pipeline stage colour). */
  color?: string;
  /** Leading icon (lucide, h-3.5 w-3.5). Replaces the colour dot. */
  icon?: ReactNode;
  /** Right-aligned count of matching items. */
  count?: number;
  /** Right-aligned status word, e.g. "Ready". */
  status?: string;
  statusTone?: "ok" | "muted" | "warn";
  disabled?: boolean;
};

type Placement = {
  left: number;
  width: number;
  maxHeight: number;
  top?: number;
  bottom?: number;
};

function computePlacement(trigger: HTMLElement, align: "left" | "right", minWidth: number): Placement {
  const r = trigger.getBoundingClientRect();
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const pad = 8;
  const gap = 6;
  const width = Math.min(Math.max(r.width, minWidth), vw - pad * 2);
  let left = align === "right" ? r.right - width : r.left;
  left = Math.min(Math.max(pad, left), vw - width - pad);
  const below = vh - r.bottom - gap - pad;
  const above = r.top - gap - pad;
  const up = below < 240 && above > below;
  return up
    ? { left, width, bottom: vh - r.top + gap, maxHeight: above }
    : { left, width, top: r.bottom + gap, maxHeight: below };
}

/** Open/close state, outside-click, Escape, reposition on scroll/resize. */
function useAnchoredMenu(align: "left" | "right", minWidth: number) {
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [placement, setPlacement] = useState<Placement | null>(null);
  const open = placement !== null;

  const reposition = useCallback(() => {
    if (triggerRef.current) setPlacement(computePlacement(triggerRef.current, align, minWidth));
  }, [align, minWidth]);

  const close = useCallback((refocus = false) => {
    setPlacement(null);
    if (refocus) triggerRef.current?.focus();
  }, []);

  const toggle = useCallback(() => {
    if (placement) close();
    else reposition();
  }, [placement, close, reposition]);

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: MouseEvent) => {
      const t = e.target as Node;
      if (triggerRef.current?.contains(t) || menuRef.current?.contains(t)) return;
      close();
    };
    const onScroll = (e: Event) => {
      if (menuRef.current && e.target instanceof Node && menuRef.current.contains(e.target)) return;
      reposition();
    };
    window.addEventListener("mousedown", onPointer);
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", onScroll, true);
    const raf = requestAnimationFrame(() => {
      const menu = menuRef.current;
      const target =
        menu?.querySelector<HTMLElement>('[aria-checked="true"]:not([disabled])') ??
        menu?.querySelector<HTMLElement>('[role^="menuitem"]:not([disabled])');
      target?.focus({ preventScroll: true });
      target?.scrollIntoView({ block: "nearest" });
    });
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("mousedown", onPointer);
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open, close, reposition]);

  return { triggerRef, menuRef, placement, open, toggle, close, reposition };
}

function onMenuKeyDown(e: ReactKeyboardEvent<HTMLDivElement>, close: (refocus?: boolean) => void) {
  const items = Array.from(
    e.currentTarget.querySelectorAll<HTMLElement>('[role^="menuitem"]:not([disabled])'),
  );
  const i = items.indexOf(document.activeElement as HTMLElement);
  if (e.key === "ArrowDown") {
    e.preventDefault();
    items[(i + 1) % items.length]?.focus();
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    items[(i - 1 + items.length) % items.length]?.focus();
  } else if (e.key === "Home") {
    e.preventDefault();
    items[0]?.focus();
  } else if (e.key === "End") {
    e.preventDefault();
    items[items.length - 1]?.focus();
  } else if (e.key === "Escape") {
    e.preventDefault();
    close(true);
  } else if (e.key === "Tab") {
    // Let native Tab traversal continue from the trigger instead of the portal.
    close(true);
  }
}

function MenuPanel({
  id,
  menuRef,
  placement,
  onKeyDown,
  children,
  label,
}: {
  id: string;
  menuRef: RefObject<HTMLDivElement | null>;
  placement: Placement;
  onKeyDown: (e: ReactKeyboardEvent<HTMLDivElement>) => void;
  children: ReactNode;
  label?: string;
}) {
  const style: CSSProperties = {
    position: "fixed",
    left: placement.left,
    width: placement.width,
    maxHeight: placement.maxHeight,
    top: placement.top,
    bottom: placement.bottom,
  };
  return createPortal(
    <div
      id={id}
      ref={menuRef}
      role="menu"
      aria-label={label}
      style={style}
      onKeyDown={onKeyDown}
      className={cn(
        "z-[200] overflow-y-auto overscroll-contain rounded-xl border p-1 shadow-xl backdrop-blur-xl",
        "border-slate-200/80 bg-white/95 shadow-slate-900/10",
        "dark:border-white/10 dark:bg-slate-900/95 dark:shadow-black/50",
      )}
    >
      {children}
    </div>,
    document.body,
  );
}

const STATUS_TONE = {
  ok: "text-emerald-600 dark:text-emerald-400",
  warn: "text-amber-600 dark:text-amber-400",
  muted: "text-slate-400 dark:text-slate-500",
} as const;

function OptionRow({
  option,
  selected,
  multiple,
  onPick,
}: {
  option: FilterOption;
  selected: boolean;
  multiple: boolean;
  onPick: () => void;
}) {
  return (
    <button
      type="button"
      tabIndex={-1}
      role={multiple ? "menuitemcheckbox" : "menuitemradio"}
      aria-checked={selected}
      disabled={option.disabled}
      onClick={onPick}
      className={cn(
        "flex w-full items-center gap-2 rounded-lg px-2 text-left text-xs outline-none transition-colors",
        option.hint ? "py-1.5" : "h-8",
        "focus-visible:bg-slate-100 dark:focus-visible:bg-white/[0.07]",
        selected
          ? "bg-slate-100/80 text-slate-900 dark:bg-white/[0.06] dark:text-white"
          : "text-slate-600 hover:bg-slate-100/80 dark:text-slate-300 dark:hover:bg-white/5",
        option.disabled && "cursor-not-allowed opacity-50",
      )}
    >
      {multiple ? (
        <span
          className={cn(
            "flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded border",
            selected ? "border-sky-500 bg-sky-500 text-white" : "border-slate-300 dark:border-white/20",
          )}
        >
          {selected ? <Check className="h-2.5 w-2.5" strokeWidth={3} /> : null}
        </span>
      ) : null}
      {option.icon ? (
        <span className="flex h-3.5 w-3.5 shrink-0 items-center justify-center text-slate-400">{option.icon}</span>
      ) : option.color ? (
        <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: option.color }} />
      ) : null}
      <span className="min-w-0 flex-1">
        <span className="block truncate">{option.label}</span>
        {option.hint ? (
          <span className="block truncate text-[11px] text-slate-400 dark:text-slate-500">{option.hint}</span>
        ) : null}
      </span>
      {option.status ? (
        <span className={cn("shrink-0 text-[11px] font-medium", STATUS_TONE[option.statusTone ?? "muted"])}>
          {option.status}
        </span>
      ) : null}
      {option.count != null ? (
        <span className="shrink-0 tabular-nums text-[11px] text-slate-400">{option.count}</span>
      ) : null}
      {!multiple ? (
        <Check className={cn("h-3.5 w-3.5 shrink-0 text-sky-500", selected ? "opacity-100" : "opacity-0")} />
      ) : null}
    </button>
  );
}

const TRIGGER_SIZE = {
  sm: "h-7 px-2.5 text-[11px]",
  md: "h-8 px-2.5 text-xs",
  lg: "h-9 px-3 text-sm",
} as const;

type SelectProps = {
  value: string;
  onChange: (value: string) => void;
  options: FilterOption[];
  /** Accessible name; also shown as a muted prefix when `showLabel` is set. */
  label: string;
  showLabel?: boolean;
  placeholder?: string;
  /**
   * field  bordered control (forms, toolbars)
   * pill   compact rounded tag tinted with the selected option's colour (stage pickers)
   * ghost  borderless, for inline use in headers
   */
  variant?: "field" | "pill" | "ghost";
  size?: keyof typeof TRIGGER_SIZE;
  align?: "left" | "right";
  /** Minimum menu width in px (defaults to the trigger width, at least 180). */
  menuWidth?: number;
  disabled?: boolean;
  className?: string;
  /** Custom trigger content; defaults to the selected option's icon/dot + label. */
  renderValue?: (option: FilterOption | undefined) => ReactNode;
};

/** Single-choice dropdown. Drop-in replacement for a native <select>. */
export function Select({
  value,
  onChange,
  options,
  label,
  showLabel = false,
  placeholder = "Select…",
  variant = "field",
  size = "md",
  align = "left",
  menuWidth = 180,
  disabled = false,
  className,
  renderValue,
}: SelectProps) {
  const menuId = useId();
  const { triggerRef, menuRef, placement, open, toggle, close } = useAnchoredMenu(align, menuWidth);
  const current = options.find((o) => o.value === value);
  const tint =
    variant === "pill" && current?.color
      ? ({
          color: current.color,
          backgroundColor: `${current.color}1a`,
          borderColor: `${current.color}59`,
        } as CSSProperties)
      : undefined;

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        aria-label={showLabel ? undefined : [label, current?.label ?? placeholder].filter(Boolean).join(", ")}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={toggle}
        onKeyDown={(e) => {
          if ((e.key === "ArrowDown" || e.key === "ArrowUp") && !open) {
            e.preventDefault();
            toggle();
          }
        }}
        style={tint}
        className={cn(
          "inline-flex min-w-0 items-center gap-1.5 transition-colors outline-none",
          "focus-visible:ring-2 focus-visible:ring-sky-500/40 disabled:cursor-not-allowed disabled:opacity-50",
          TRIGGER_SIZE[size],
          variant === "field" &&
            "rounded-lg border border-slate-200/80 bg-white/50 text-slate-700 hover:border-slate-300 dark:border-white/10 dark:bg-white/[0.03] dark:text-slate-200 dark:hover:border-white/20",
          variant === "pill" &&
            cn(
              "rounded-full border font-medium",
              !tint && "border-slate-200/80 text-slate-700 dark:border-white/10 dark:text-slate-200",
            ),
          variant === "ghost" &&
            "rounded-lg text-slate-700 hover:bg-slate-100/80 dark:text-slate-200 dark:hover:bg-white/5",
          className,
        )}
      >
        {showLabel ? <span className="shrink-0 text-slate-500 dark:text-slate-400">{label}</span> : null}
        {renderValue ? (
          renderValue(current)
        ) : (
          <>
            {current?.icon ? (
              <span className="flex h-3.5 w-3.5 shrink-0 items-center justify-center opacity-80">{current.icon}</span>
            ) : current?.color && variant !== "pill" ? (
              <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: current.color }} />
            ) : null}
            <span className="min-w-0 flex-1 truncate text-left font-medium">{current?.label ?? placeholder}</span>
          </>
        )}
        <ChevronDown
          className={cn("h-3.5 w-3.5 shrink-0 opacity-60 transition-transform", open && "rotate-180")}
        />
      </button>
      {placement ? (
        <MenuPanel
          id={menuId}
          menuRef={menuRef}
          placement={placement}
          label={label}
          onKeyDown={(e) => onMenuKeyDown(e, close)}
        >
          {options.map((o) => (
            <OptionRow
              key={o.value}
              option={o}
              multiple={false}
              selected={o.value === value}
              onPick={() => {
                close(true);
                if (o.value !== value) onChange(o.value);
              }}
            />
          ))}
        </MenuPanel>
      ) : null}
    </>
  );
}

type FilterMenuProps = {
  label: string;
  options: FilterOption[];
  selected: string[];
  onChange: (next: string[]) => void;
  /** Allow several values; empty selection means "any". */
  multiple?: boolean;
  /** Text shown when nothing is selected (multi-select only). */
  emptyText?: string;
  align?: "left" | "right";
  className?: string;
};

/** "Label: value" toolbar dropdown for list filters; multi-select capable. */
export function FilterMenu({
  label,
  options,
  selected,
  onChange,
  multiple = false,
  emptyText = "Any",
  align = "left",
  className,
}: FilterMenuProps) {
  const menuId = useId();
  const { triggerRef, menuRef, placement, open, toggle, close } = useAnchoredMenu(align, 224);
  const picked = options.filter((o) => selected.includes(o.value));
  const summary = !picked.length
    ? emptyText
    : picked.length === 1
      ? picked[0].label
      : `${picked[0].label} +${picked.length - 1}`;
  const active = multiple && picked.length > 0;

  const pick = (value: string) => {
    if (!multiple) {
      close(true);
      onChange([value]);
      return;
    }
    onChange(selected.includes(value) ? selected.filter((v) => v !== value) : [...selected, value]);
  };

  return (
    <div className={cn("min-w-0", className)}>
      <button
        ref={triggerRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={toggle}
        onKeyDown={(e) => {
          if ((e.key === "ArrowDown" || e.key === "ArrowUp") && !open) {
            e.preventDefault();
            toggle();
          }
        }}
        className={cn(
          "flex h-8 w-full min-w-0 items-center gap-1.5 rounded-lg border px-2.5 text-xs outline-none transition-colors",
          "focus-visible:ring-2 focus-visible:ring-sky-500/40",
          active
            ? "border-sky-500/40 bg-sky-500/10 text-sky-800 dark:text-sky-100"
            : "border-slate-200/80 bg-white/50 text-slate-700 hover:border-slate-300 dark:border-white/10 dark:bg-white/[0.03] dark:text-slate-200 dark:hover:border-white/20",
        )}
      >
        <span className="shrink-0 text-slate-500 dark:text-slate-400">{label}</span>
        <span className="min-w-0 flex-1 truncate text-left font-medium">{summary}</span>
        <ChevronDown
          className={cn("h-3.5 w-3.5 shrink-0 text-slate-400 transition-transform", open && "rotate-180")}
        />
      </button>
      {placement ? (
        <MenuPanel
          id={menuId}
          menuRef={menuRef}
          placement={placement}
          label={label}
          onKeyDown={(e) => onMenuKeyDown(e, close)}
        >
          {options.map((o) => (
            <OptionRow
              key={o.value}
              option={o}
              multiple={multiple}
              selected={selected.includes(o.value)}
              onPick={() => pick(o.value)}
            />
          ))}
          {multiple && selected.length ? (
            <div className="mt-1 border-t border-slate-200/70 px-1 pt-1 dark:border-white/10">
              <button
                type="button"
                role="menuitem"
                tabIndex={-1}
                onClick={() => {
                  close(true);
                  onChange([]);
                }}
                className="h-7 w-full rounded-md px-1 text-left text-[11px] font-medium text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
              >
                Clear selection
              </button>
            </div>
          ) : null}
        </MenuPanel>
      ) : null}
    </div>
  );
}

/** Toggle chip; several can be on at once. */
export function FilterChip({
  active,
  onClick,
  title,
  children,
}: {
  active: boolean;
  onClick: () => void;
  title?: string;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      title={title}
      onClick={onClick}
      className={cn(
        "inline-flex h-7 items-center gap-1 rounded-full border px-2.5 text-[11px] font-medium outline-none transition-colors",
        "focus-visible:ring-2 focus-visible:ring-sky-500/40",
        active
          ? "border-sky-500/40 bg-sky-500/10 text-sky-800 dark:text-sky-100"
          : "border-slate-200/80 text-slate-600 hover:border-slate-300 hover:text-slate-800 dark:border-white/10 dark:text-slate-400 dark:hover:border-white/20 dark:hover:text-slate-200",
      )}
    >
      {active ? <Check className="h-3 w-3" strokeWidth={2.5} /> : null}
      {children}
    </button>
  );
}
