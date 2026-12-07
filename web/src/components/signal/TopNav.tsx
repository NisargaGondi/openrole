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
import { NotificationsPanel } from "@/components/signal/NotificationsPanel";
import { SearchPalette } from "@/components/signal/SearchPalette";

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

export function TopNav() {
  const path = usePathname();
  const { theme, toggle, ready } = useTheme();
  const [searchOpen, setSearchOpen] = useState(false);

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

  return (
    <>
      <SearchPalette open={searchOpen} onClose={() => setSearchOpen(false)} />
      <div className="sticky top-0 z-50 w-full px-2 pt-2 md:px-3">
        <header className="glass-float relative flex w-full items-center justify-between gap-2 overflow-visible rounded-full px-3 py-2 md:gap-3 md:px-5 md:py-2.5">
          <Link href="/" className="flex shrink-0 items-center gap-2.5">
            <span className="relative flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-sky-500 to-emerald-600 text-white shadow-md shadow-sky-500/30">
              <Radio className="h-5 w-5" />
            </span>
            <span className="hidden text-base font-semibold tracking-tight text-heading sm:inline">
              OpenRole
            </span>
          </Link>

          <nav className="hidden items-center gap-0.5 xl:flex">
            {NAV.map(({ href, label, icon: Icon, title }) => (
              <Link
                key={label}
                href={href}
                title={title}
                className={cn(
                  "relative flex items-center gap-1.5 rounded-full px-3 py-2 text-sm font-semibold transition",
                  isActive(href) ? "glass-chip-active" : "glass-chip-idle",
                )}
              >
                <Icon className="h-3.5 w-3.5 opacity-70" />
                {label}
              </Link>
            ))}
          </nav>

          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => setSearchOpen(true)}
              className="rounded-full p-2 text-slate-400 transition hover:bg-sky-50 hover:text-sky-700 dark:hover:bg-slate-800"
              aria-label="Quick find role"
              title="Quick find saved role (⌘K)"
            >
              <Search className="h-5 w-5" />
            </button>
            <button
              type="button"
              onClick={toggle}
              className="hidden rounded-full p-2 text-slate-400 transition hover:bg-sky-50 hover:text-sky-700 dark:hover:bg-slate-800 sm:block"
              aria-label="Toggle theme"
            >
              {ready ? (theme === "dark" ? <Sun className="h-5 w-5" /> : <Moon className="h-5 w-5" />) : <Moon className="h-5 w-5" />}
            </button>
            <NotificationsPanel />
            <div className="relative ml-1 flex h-7 w-7 items-center justify-center rounded-full bg-gradient-to-br from-sky-500 to-teal-400 text-[10px] font-semibold text-white ring-1 ring-white/60 dark:ring-slate-800/60" title="You" aria-label="You">
              You
            </div>
          </div>
        </header>

        <nav className="mt-1.5 flex w-full gap-0.5 overflow-x-auto rounded-full bg-white/40 px-1.5 py-1 dark:bg-slate-900/30 xl:hidden">
          {NAV.map(({ href, label }) => (
            <Link
              key={label}
              href={href}
              className={cn(
                "shrink-0 rounded-full px-2.5 py-1 text-[11px] font-medium transition",
                isActive(href) ? "glass-chip-active" : "text-muted hover:text-heading",
              )}
            >
              {label}
            </Link>
          ))}
        </nav>
      </div>
    </>
  );
}
