import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Menu, X } from "lucide-react";
import { Link, NavLink, useLocation } from "react-router-dom";

import { useAuth } from "../../AuthContext";
import { RunPill } from "../../runs/RunPill";
import { PaletteButton } from "../../shell/CommandPalette";
import { InboxButton } from "../../shell/Inbox";
import { CONFIGURATION, isFullWidth, navLabel, OVERVIEW } from "../../shell/nav";
import { UserMenu } from "../../shell/UserMenu";
import { Logo } from "../../ui/Logo";
import type { ShellProps } from "../types";
import { phraseText } from "./text";

/** Shell of "phrase" (docs/design/mockups-v1/phrase-accueil): words at the top, over the colour of the dashboard. */
export function PhraseShell({ children, t, language, onLanguageChange, themePreference, onThemeChange, newDisks, status }: ShellProps) {
  const text = phraseText(t);
  const location = useLocation();
  const { username, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement | null>(null);
  useEffect(() => setOpen(false), [location.pathname]);
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);
  const down = !status.proxmoxConnected || !status.agentConnected || status.pbsConnected === false;

  return (
    <div className="ph-shell">
      <header className="ph-top" data-open={open ? "" : undefined}>
        <button ref={button} type="button" className="ph-icon ph-burger" aria-label={open ? t.shell.close : t.shell.menu} aria-expanded={open} aria-controls="ph-nav" onClick={() => setOpen(!open)}>
          {open ? <X aria-hidden /> : <Menu aria-hidden />}
        </button>
        <Logo className="ph-logo" />
        <nav id="ph-nav" className="ph-nav" aria-label={t.shell.menu}>
          {[...OVERVIEW, ...CONFIGURATION].map((item) => (
            <NavLink key={item.to} to={item.to} end={item.to === "/"}>
              {navLabel(item.key, t)}
              {item.key === "disks" && newDisks > 0 ? <span className="ph-count">{t.shell.newDisks.replace("{n}", String(newDisks))}</span> : null}
            </NavLink>
          ))}
        </nav>
        <div className="ph-tools">
          {/* The dashboard already says it, in large. */}
          {location.pathname === "/" ? null : <RunPill t={t} className="ph-pill" />}
          {down && location.pathname !== "/" ? (
            <Link to="/integrations" className="ph-icon ph-down" aria-label={text.down} title={text.down} data-links="down">
              <AlertTriangle aria-hidden />
            </Link>
          ) : null}
          <PaletteButton t={t} label={text.search} />
          <InboxButton t={t} language={language} />
          <UserMenu
            t={t}
            username={username ?? "?"}
            language={language}
            onLanguageChange={onLanguageChange}
            themePreference={themePreference}
            onThemeChange={onThemeChange}
            onLogout={() => void logout()}
            placement="bottom-end"
            mini
          />
        </div>
      </header>
      <main className="ph-content" data-shell-content data-wide={isFullWidth(location.pathname) ? "" : undefined}>
        {children}
      </main>
    </div>
  );
}
