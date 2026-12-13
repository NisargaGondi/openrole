"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import {
  BarChart3,
  Briefcase,
  Moon,
  Radar,
  Radio,
  Search,
  Send,
  Settings,
  Sun,
  Zap,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { useTheme } from "@/components/signal/ThemeProvider";
import { NAV_ICON_BUTTON, NotificationsPanel } from "@/components/signal/NotificationsPanel";
import { SearchPalette, useIsMac } from "@/components/signal/SearchPalette";

const NAV = [
  {
    href: "/",
    label: "Signal",
    icon: Zap,
    title: "Mission control",
  },
  { href: "/scout", label: "Scout", icon: Radar },
  {
    href: "/jobs",
    label: "Jobs",
    icon: Briefcase,
    title: "Saved roles and drafts",
  },
  { href: "/outreach", label: "Send", icon: Send, title: "Review and send drafts" },
  { href: "/analytics", label: "Analytics", icon: BarChart3 },
  { href: "/settings", label: "Settings", icon: Settings },
];

const TAB =
  "flex h-8 shrink-0 items-center gap-1.5 rounded-full px-3 text-sm font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-sky-500/40";
const TAB_ACTIVE = "bg-slate-900/[0.07] text-[color:var(--text-heading)] dark:bg-white/[0.1]";
const TAB_IDLE =
  "text-[color:var(--text-muted)] hover:bg-slate-900/[0.04] hover:text-[color:var(--text-heading)] dark:hover:bg-white/[0.05]";

export function TopNav() {
  const path = usePathname();
  const { theme, toggle, ready } = useTheme();
  const [searchOpen, setSearchOpen] = useState(false);
  const isMac = useIsMac();
  const shortcut = isMac ? "⌘K" : "Ctrl K";

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "k") {
        e.preventDefault();
        setSearchOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const isActive = (href: string) => {
    if (href === "/") return path === "/";
    return path === href || path.startsWith(`${href}/`);
  };

  const tabs = (compact: boolean) =>
    NAV.map(({ href, label, icon: Icon, title }) => {
      const active = isActive(href);
      return (
        <Link
          key={label}
          href={href}
          title={title}
          aria-current={active ? "page" : undefined}
          className={cn(TAB, active ? TAB_ACTIVE : TAB_IDLE, compact && "h-9 justify-center px-1.5 text-xs sm:px-2.5 sm:text-sm")}
        >
          <Icon
            aria-hidden
            className={cn(
              "h-3.5 w-3.5 shrink-0",
              compact && "hidden sm:block",
              active ? "text-sky-600 dark:text-sky-300" : "opacity-70",
            )}
          />
          {label}
        </Link>
      );
    });

  const themeLabel = !ready ? "Toggle theme" : theme === "dark" ? "Switch to light theme" : "Switch to dark theme";

  return (
    <>
      {/* Mounted only while open, so each open starts with an empty query and the first row selected. */}
      {searchOpen ? <SearchPalette open onClose={() => setSearchOpen(false)} /> : null}
      <div data-app-nav className="sticky top-0 z-50 w-full px-2 pt-2 md:px-3">
        <header className="glass-float relative w-full overflow-visible rounded-2xl p-2 lg:rounded-full">
          <div className="flex items-center gap-2 lg:grid lg:grid-cols-[1fr_auto_1fr]">
            <Link
              href="/"
              aria-label="OpenRole home"
              className="flex shrink-0 items-center gap-2.5 justify-self-start rounded-full pr-2 outline-none focus-visible:ring-2 focus-visible:ring-sky-500/40"
            >
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-sky-500 to-emerald-600 text-white shadow-sm shadow-sky-500/30">
                <Radio className="h-4 w-4" aria-hidden />
              </span>
              <span className="text-[15px] font-semibold tracking-tight text-heading">OpenRole</span>
            </Link>

            <nav aria-label="Main" className="hidden items-center gap-1 lg:flex">
              {tabs(false)}
            </nav>

            <div className="ml-auto flex items-center gap-1 lg:ml-0 lg:justify-self-end">
              <button
                type="button"
                onClick={() => setSearchOpen(true)}
                aria-label="Search saved roles"
                aria-keyshortcuts={isMac ? "Meta+K" : "Control+K"}
                className={cn(
                  "hidden h-8 items-center gap-2 rounded-full border px-3 text-xs outline-none transition xl:inline-flex",
                  "border-slate-900/[0.08] bg-white/40 text-[color:var(--text-muted)] hover:border-slate-900/15 hover:text-[color:var(--text-heading)]",
                  "focus-visible:ring-2 focus-visible:ring-sky-500/40",
                  "dark:border-white/10 dark:bg-white/[0.03] dark:hover:border-white/20",
                )}
              >
                <Search className="h-3.5 w-3.5" aria-hidden />
                <span className="pr-4">Search roles</span>
                <kbd className="font-sans text-[10px] font-semibold opacity-80">{shortcut}</kbd>
              </button>
              <button
                type="button"
                onClick={() => setSearchOpen(true)}
                className={cn(NAV_ICON_BUTTON, "xl:hidden")}
                aria-label="Search saved roles"
                title={`Search saved roles (${shortcut})`}
              >
                <Search className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={toggle}
                className={NAV_ICON_BUTTON}
                aria-label={themeLabel}
                title={themeLabel}
              >
                {/* The .dark class is set before paint, so CSS picks the icon without a flash. */}
                <Moon className="h-4 w-4 dark:hidden" />
                <Sun className="hidden h-4 w-4 dark:block" />
              </button>
              <NotificationsPanel />
            </div>
          </div>

          <nav aria-label="Main" className="mt-1.5 flex justify-between gap-0.5 overflow-x-auto sm:justify-start sm:gap-1 lg:hidden">
            {tabs(true)}
          </nav>
        </header>
      </div>
    </>
  );
}
