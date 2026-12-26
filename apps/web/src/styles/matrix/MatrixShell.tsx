import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Menu, X } from "lucide-react";
import { Link, NavLink, useLocation } from "react-router-dom";

import { useAuth } from "../../AuthContext";
import { RunPill } from "../../runs/RunPill";
import { PaletteButton } from "../../shell/CommandPalette";
import { InboxButton } from "../../shell/Inbox";
import { CONFIGURATION, isFullWidth, navLabel, OVERVIEW } from "../../shell/nav";
import { UserMenu } from "../../shell/UserMenu";
import { Logo, LogoMark } from "../../ui/Logo";
import { PHONE, useMedia } from "../../ui/useMedia";
import { fill } from "../../views/format";
import type { ShellProps } from "../types";
import { matrixText } from "./text";

/** Shell of "matrix" (docs/design/mockups-v1/matrice-accueil): a menu of words, a thin line of tools. */
export function MatrixShell({ children, t, language, onLanguageChange, themePreference, onThemeChange, newDisks, collapsed = false, status }: ShellProps) {
  const text = matrixText(t);
  const location = useLocation();
  const phone = useMedia(PHONE);
  const { username, logout } = useAuth();
  const [drawer, setDrawer] = useState(false);
  const button = useRef<HTMLButtonElement | null>(null);
  const mini = collapsed && !phone;

  useEffect(() => setDrawer(false), [location.pathname]);
  useEffect(() => {
    if (!drawer) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setDrawer(false);
      button.current?.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [drawer]);

  const down = [
    status.proxmoxConnected ? null : text.names.pve,
    status.pbsConnected === false ? text.names.pbs : null,
    status.agentConnected ? null : text.names.agent,
  ].filter((name): name is string => name !== null);
  const names = down.length > 1 ? fill(text.and, { first: down.slice(0, -1).join(", "), last: down[down.length - 1] }) : "";

  return (
    <div className="mx-shell" data-mini={mini ? "" : undefined}>
      {phone && drawer ? <button type="button" className="mx-backdrop" aria-label={t.shell.close} onClick={() => setDrawer(false)} /> : null}
      <nav className="mx-nav" id="mx-nav" aria-label={t.shell.menu} data-open={drawer ? "" : undefined}>
        <div className="mx-logo">{mini ? <LogoMark /> : <Logo />}</div>
        <div className="mx-nav-list">
          {[...OVERVIEW, ...CONFIGURATION].map((item) => (
            <NavLink key={item.to} to={item.to} end={item.to === "/"} title={mini ? navLabel(item.key, t) : undefined} className="mx-nav-item">
              {mini ? <item.icon aria-hidden /> : null}
              <span className={mini ? "sr-only" : undefined}>{navLabel(item.key, t)}</span>
              {item.key === "disks" && newDisks > 0 ? <span className="mx-nav-count">{mini ? newDisks : t.shell.newDisks.replace("{n}", String(newDisks))}</span> : null}
            </NavLink>
          ))}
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

      <div className="mx-main">
        <header className="mx-tools">
          <button ref={button} type="button" className="mx-icon-button mx-only-phone" aria-label={t.shell.menu} aria-expanded={drawer} aria-controls="mx-nav" onClick={() => setDrawer(!drawer)}>
            {drawer ? <X aria-hidden /> : <Menu aria-hidden />}
          </button>
          {down.length ? (
            <Link to="/integrations" className="mx-down" data-links="down">
              <AlertTriangle aria-hidden />
              <span>{down.length === 1 ? fill(text.down.one, { name: down[0] }) : fill(text.down.many, { names })}</span>
            </Link>
          ) : null}
          <span className="mx-tools-end">
            <RunPill t={t} className="mx-pill" />
            <PaletteButton t={t} label={text.search} />
            <InboxButton t={t} language={language} />
          </span>
        </header>
        <main className="mx-content" data-shell-content data-wide={isFullWidth(location.pathname) ? "" : undefined}>
          {children}
        </main>
      </div>
    </div>
  );
}
