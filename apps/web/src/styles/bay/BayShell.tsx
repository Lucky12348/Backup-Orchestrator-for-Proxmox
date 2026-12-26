import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { ArrowLeft, Menu, PanelRight, X } from "lucide-react";
import { NavLink, useLocation } from "react-router-dom";

import { useAuth } from "../../AuthContext";
import { cn } from "../../components/ui/utils";
import { ShellAreasContext, type ShellAreas } from "../../shell/areas";
import { PaletteButton } from "../../shell/CommandPalette";
import { InboxButton } from "../../shell/Inbox";
import { CONFIGURATION, navLabel, OVERVIEW, type NavEntry } from "../../shell/nav";
import { UserMenu } from "../../shell/UserMenu";
import { Logo, LogoMark } from "../../ui/Logo";
import { PHONE, useMedia } from "../../ui/useMedia";
import type { ShellProps } from "../types";
import { BayStatus } from "./BayStatus";
import { PANEL, panelWidth } from "./bayModel";
import { bayText } from "./text";

const WIDTH_KEY = "pbo:bay-panel";
const CLOSED_KEY = "pbo:bay-panel-closed";

function stored(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null; // private mode
  }
}
function store(key: string, value: string) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* private mode: for this visit only */
  }
}

/**
 * Shell of "bay" (docs/design/mockups-v1): menu, toolbar, content, details
 * panel, status bar. On a computer the window does not scroll, each area does.
 * On a phone: a page that scrolls, the menu as a drawer, the panel full page.
 */
export function BayShell({ children, t, language, onLanguageChange, themePreference, onThemeChange, newDisks, collapsed = false, status }: ShellProps) {
  const text = bayText(t);
  const location = useLocation();
  const phone = useMedia(PHONE);
  const { username, logout } = useAuth();
  const [toolbar, setToolbar] = useState<HTMLElement | null>(null);
  const [panel, setPanel] = useState<HTMLElement | null>(null);
  const [panels, setPanels] = useState(0);
  const [width, setWidth] = useState(() => panelWidth(stored(WIDTH_KEY)));
  const [closed, setClosed] = useState(() => stored(CLOSED_KEY) === "1");
  // Phones: the panel covers the page, so only on the page where something was just chosen.
  const [coveringOn, setCoveringOn] = useState<string | null>(null);
  const covering = coveringOn === location.pathname;
  const [drawer, setDrawer] = useState(false);
  const drawerButton = useRef<HTMLButtonElement | null>(null);
  const closeButton = useRef<HTMLButtonElement | null>(null);
  const cameFrom = useRef<HTMLElement | null>(null);

  useEffect(() => setDrawer(false), [location.pathname]);

  const setPanelClosed = useCallback((value: boolean) => {
    setClosed(value);
    store(CLOSED_KEY, value ? "1" : "0");
  }, []);
  const registerPanel = useCallback(() => {
    setPanels((count) => count + 1);
    return () => setPanels((count) => count - 1);
  }, []);
  const showPanel = useCallback(() => {
    cameFrom.current = document.activeElement as HTMLElement | null;
    setCoveringOn(location.pathname);
    setPanelClosed(false);
  }, [location.pathname, setPanelClosed]);
  const areas = useMemo<ShellAreas>(() => ({ toolbar, panel, registerPanel, showPanel }), [toolbar, panel, registerPanel, showPanel]);

  const hasPanel = panels > 0;
  const open = hasPanel && (phone ? covering : !closed);
  const full = phone && open;
  useEffect(() => {
    if (full) closeButton.current?.focus();
  }, [full]);
  const closePanel = () => {
    if (phone) {
      setCoveringOn(null);
      cameFrom.current?.focus();
    } else setPanelClosed(true);
  };
  useEffect(() => {
    if (!drawer) return undefined;
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setDrawer(false);
      drawerButton.current?.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [drawer]);

  const resize = (value: number) => {
    const next = panelWidth(value);
    setWidth(next);
    store(WIDTH_KEY, String(next));
  };
  const onDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (event.currentTarget.hasPointerCapture(event.pointerId)) resize(window.innerWidth - event.clientX);
  };
  const onResizeKey = (event: KeyboardEvent) => {
    const next = { ArrowLeft: width + 16, ArrowRight: width - 16, Home: PANEL.min, End: PANEL.max }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    resize(next);
  };

  const mini = collapsed && !phone;
  const entry = (item: NavEntry) => (
    <NavLink key={item.to} to={item.to} end={item.to === "/"} title={mini ? navLabel(item.key, t) : undefined} className="bay-nav-item">
      <item.icon aria-hidden />
      <span className={mini ? "sr-only" : "bay-nav-label"}>{navLabel(item.key, t)}</span>
      {item.key === "disks" && newDisks > 0 ? <span className="bay-nav-count">{mini ? newDisks : t.shell.newDisks.replace("{n}", String(newDisks))}</span> : null}
    </NavLink>
  );

  return (
    <ShellAreasContext.Provider value={areas}>
      <div className="bay-shell" data-panel={hasPanel ? (open ? "open" : "closed") : "none"} data-mini={mini ? "" : undefined} style={{ "--bay-panel": `${width}px` } as React.CSSProperties}>
        {phone && drawer ? <button type="button" className="bay-backdrop" aria-label={t.shell.close} onClick={() => setDrawer(false)} /> : null}
        <nav className="bay-nav" aria-label={t.shell.menu} data-open={drawer ? "" : undefined} data-collapsed={mini ? "" : undefined} id="bay-nav">
          <div className="bay-logo">{mini ? <LogoMark /> : <Logo />}</div>
          <div className="bay-nav-list">
            {OVERVIEW.map(entry)}
            <hr />
            {CONFIGURATION.map(entry)}
          </div>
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
        </nav>

        <header className="bay-toolbar">
          <button ref={drawerButton} type="button" className="bay-icon-button bay-only-phone" aria-label={t.shell.menu} aria-expanded={drawer} aria-controls="bay-nav" onClick={() => setDrawer(!drawer)}>
            {drawer ? <X aria-hidden /> : <Menu aria-hidden />}
          </button>
          <div ref={setToolbar} className="bay-toolbar-page" />
          <div className="bay-toolbar-app">
            <PaletteButton t={t} label={text.search} />
            <InboxButton t={t} language={language} />
            {hasPanel && !open && !phone ? (
              <button type="button" className="bay-icon-button" aria-label={text.details} title={text.details} onClick={() => setPanelClosed(false)} data-open-details>
                <PanelRight aria-hidden />
              </button>
            ) : null}
          </div>
        </header>

        <main className="bay-content" data-shell-content data-scroll-area>
          {children}
        </main>

        <aside className={cn("bay-panel", full && "bay-panel-full")} aria-label={text.details} hidden={!open} onKeyDown={(event) => event.key === "Escape" && full && !event.defaultPrevented && closePanel()}>
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label={text.resize}
            aria-valuenow={width}
            aria-valuemin={PANEL.min}
            aria-valuemax={PANEL.max}
            tabIndex={0}
            className="bay-resize"
            onPointerDown={(event) => {
              event.preventDefault();
              event.currentTarget.setPointerCapture(event.pointerId);
            }}
            onPointerMove={onDrag}
            onKeyDown={onResizeKey}
          />
          <button ref={closeButton} type="button" className="bay-icon-button bay-panel-close" aria-label={text.closeDetails} title={text.closeDetails} onClick={closePanel}>
            {phone ? <ArrowLeft aria-hidden /> : <X aria-hidden />}
            {phone ? <span>{text.backTo}</span> : null}
          </button>
          <div ref={setPanel} className="bay-panel-body" />
        </aside>

        <BayStatus status={status} language={language} t={t} />
      </div>
    </ShellAreasContext.Provider>
  );
}
