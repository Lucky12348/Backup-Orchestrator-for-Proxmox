import { useEffect, useState, type ReactNode } from "react";
import { Menu, Monitor, Moon, Sun, X } from "lucide-react";
import { NavLink, useLocation } from "react-router-dom";

import { useAuth } from "../../AuthContext";
import { cn } from "../../components/ui/utils";
import { RunPill } from "../../runs/RunPill";
import { PaletteButton } from "../../shell/CommandPalette";
import { InboxButton } from "../../shell/Inbox";
import { CONFIGURATION, currentEntry, isFullWidth, navLabel, OVERVIEW, type NavEntry } from "../../shell/nav";
import { UserMenu } from "../../shell/UserMenu";
import { Logo, LogoMark } from "../../ui/Logo";
import { StatusDot } from "../../ui/StatusDot";
import type { ShellProps } from "../types";

/**
 * Classic shell (docs/design/mockups/dashboard.html): sidebar, top bar
 * (breadcrumb, ⌘K search, running-task pill, theme, bell), user block.
 */
export function ClassicShell({
  children,
  t,
  language,
  onLanguageChange,
  themePreference,
  onThemeCycle,
  onThemeChange,
  newDisks,
  collapsed = false,
}: ShellProps) {
  const location = useLocation();
  const { username, logout } = useAuth();
  const [mobileOpen, setMobileOpen] = useState(false);
  const ThemeIcon = themePreference === "system" ? Monitor : themePreference === "light" ? Sun : Moon;

  useEffect(() => setMobileOpen(false), [location.pathname]);

  const current = currentEntry(location.pathname);
  const label = (key: NavEntry["key"]) => navLabel(key, t);

  const renderSidebar = (mini: boolean) => (
    // No text caret / selection in the menu (a caret showed under "Settings").
    <aside
      className={cn(
        "flex h-full select-none flex-col gap-0.5 border-r border-border bg-surface pb-4 pt-5 [caret-color:transparent]",
        mini ? "w-16 items-center px-2" : "w-[248px] px-4",
      )}
      data-collapsed={mini ? "" : undefined}
    >
      <div className={cn("flex items-center gap-2 pb-5", mini ? "justify-center" : "px-1.5")}>{mini ? <LogoMark /> : <Logo />}</div>
      {mini ? null : <SectionLabel>{t.shell.overview}</SectionLabel>}
      {OVERVIEW.map((item) => (
        <NavItem key={item.to} to={item.to} icon={item.icon} label={label(item.key)} mini={mini} badge={item.key === "disks" && newDisks > 0}>
          {item.key === "disks" && newDisks > 0 && !mini ? (
            <StatusDot tone="warn" className="text-xs">
              {t.shell.newDisks.replace("{n}", String(newDisks))}
            </StatusDot>
          ) : null}
        </NavItem>
      ))}
      {mini ? <div className="my-2 h-px w-8 bg-border" /> : <SectionLabel className="pt-4">{t.shell.configuration}</SectionLabel>}
      {CONFIGURATION.map((item) => (
        <NavItem key={item.to} to={item.to} icon={item.icon} label={label(item.key)} mini={mini} />
      ))}
      <div className="min-h-6 flex-1" />
      <UserMenu
        t={t}
        username={username ?? "?"}
        language={language}
        onLanguageChange={onLanguageChange}
        themePreference={themePreference}
        onThemeChange={onThemeChange}
        onLogout={() => void logout()}
        mini={mini}
      />
    </aside>
  );

  return (
    <div className="flex min-h-screen">
      <div className="sticky top-0 hidden h-screen shrink-0 lg:block">{renderSidebar(collapsed)}</div>
      {mobileOpen ? (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div className="h-full">{renderSidebar(false)}</div>
          <button type="button" aria-label={t.shell.close} className="flex-1 bg-black/50" onClick={() => setMobileOpen(false)}>
            <X className="ml-auto mr-4 mt-4 h-5 w-5 text-white" />
          </button>
        </div>
      ) : null}

      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex min-h-[60px] flex-wrap items-center gap-3 border-b border-border px-4 py-3 sm:px-7">
          <button type="button" aria-label={t.shell.menu} className="rounded-md p-1.5 text-muted hover:bg-subtle lg:hidden" onClick={() => setMobileOpen(true)}>
            <Menu className="h-5 w-5" />
          </button>
          <nav aria-label={t.shell.breadcrumb} className="flex flex-1 items-center gap-2 text-sm">
            <span className="text-faint">PBO</span>
            <span className="text-faint">/</span>
            <span className="font-medium">{current ? label(current.key) : ""}</span>
          </nav>
          {/* B55: ⌘K palette (search + actions); a magnifier on mobile. */}
          <PaletteButton t={t} />
          {/* Small screens: the running task gets its own line, under the icons. */}
          <RunPill t={t} className="order-last w-full sm:order-none sm:w-auto [&>button]:min-w-0 [&>button]:flex-1 sm:[&>button]:flex-none" />
          <button
            type="button"
            aria-label={t.shell.theme[themePreference]}
            title={t.shell.theme[themePreference]}
            onClick={onThemeCycle}
            className="flex h-[34px] w-[34px] items-center justify-center rounded-lg border border-border text-muted hover:bg-subtle"
          >
            <ThemeIcon className="h-4 w-4" />
          </button>
          {/* B55: the inbox replaces the bell. */}
          <InboxButton t={t} language={language} />
        </header>
        {/* B27: fluid content, side padding, a wide cap centred only beyond it. */}
        <div
          data-shell-content
          className={cn(
            // B27: the whole useful width (side padding only), up to ~2200 px; no centring.
            "w-full px-4 py-5 sm:px-7 sm:py-7 2xl:px-10",
            !isFullWidth(location.pathname) && "max-w-[2200px]",
          )}
        >
          {children}
        </div>
      </main>
    </div>
  );
}

function SectionLabel({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("px-2.5 pb-1.5 pt-2 text-[11px] font-medium uppercase tracking-[0.04em] text-faint", className)}>{children}</div>;
}

function NavItem({
  to,
  icon: Icon,
  label,
  children,
  mini = false,
  badge = false,
}: {
  to: string;
  icon: NavEntry["icon"];
  label: string;
  children?: ReactNode;
  mini?: boolean;
  badge?: boolean;
}) {
  return (
    <NavLink
      to={to}
      end={to === "/"}
      title={mini ? label : undefined}
      className={({ isActive }) =>
        cn(
          "relative flex items-center gap-2.5 rounded-md text-sm transition-colors hover:bg-hover",
          mini ? "h-9 w-9 justify-center" : "px-2.5 py-2",
          isActive ? "bg-hover font-medium text-fg" : "text-muted",
        )
      }
    >
      <Icon className="h-4 w-4" />
      <span className={mini ? "sr-only" : "flex-1"}>{label}</span>
      {mini && badge ? <span aria-hidden className="absolute right-1.5 top-1.5 h-[7px] w-[7px] rounded-full bg-warning" /> : null}
      {children}
    </NavLink>
  );
}
