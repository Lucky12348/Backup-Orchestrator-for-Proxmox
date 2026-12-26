import { useCallback, useEffect, useRef, useState } from "react";
import { Menu } from "lucide-react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { useAuth } from "../../AuthContext";
import type { TranslationDictionary } from "../../i18n";
import { useActiveRun } from "../../runs/useActiveRun";
import { useRunMonitor } from "../../runs/RunMonitor";
import { PaletteButton } from "../../shell/CommandPalette";
import { InboxButton } from "../../shell/Inbox";
import { isFullWidth } from "../../shell/nav";
import { UserMenu } from "../../shell/UserMenu";
import { useToast } from "../../ui/toast";
import { PHONE, useMedia } from "../../ui/useMedia";
import { useCommands } from "../../views/commands";
import { findDiskBySerial } from "../../views/dashboard/dashboardModel";
import { useReadyDisk } from "../../views/disks/useReadyDisk";
import { fill } from "../../views/format";
import type { ShellProps, ShellStatus } from "../types";
import { ConsoleDataProvider, useConsole } from "./ConsoleData";
import { nextStep } from "./consoleModel";
import { ConsoleTasks } from "./ConsoleTasks";
import { ConsoleTree } from "./ConsoleTree";
import { MarkIcon } from "./icons";
import { store, stored } from "./stored";
import { consoleText } from "./text";

const TREE_KEY = "pbo:console-tree";

/** Shell of "console" (docs/design/mockups-v2): header, tree, page, tasks. */
export function ConsoleShell(props: ShellProps) {
  return (
    <ConsoleDataProvider disks={props.disks} vms={props.vms} status={props.status} actions={props.actions}>
      <Frame {...props} />
    </ConsoleDataProvider>
  );
}

function Frame({ children, t, language, onLanguageChange, themePreference, onThemeChange, collapsed = false, status }: ShellProps) {
  const text = consoleText(t);
  const { pathname } = useLocation();
  const phone = useMedia(PHONE);
  const { username, logout } = useAuth();
  const commands = useCommands();
  const active = useActiveRun(t);
  const backup = useBackupNow(t);
  const [folded, setFolded] = useState(() => (stored(TREE_KEY) ?? (collapsed ? "0" : "1")) === "0");
  // On a phone, or when it is folded, the tree opens over the page.
  const [drawer, setDrawer] = useState(false);
  const button = useRef<HTMLButtonElement | null>(null);
  const tree = useRef<HTMLElement | null>(null);
  const content = useRef<HTMLElement | null>(null);
  useRunPages();

  useEffect(() => {
    setDrawer(false);
    content.current?.scrollTo({ top: 0 });
  }, [pathname]);
  useEffect(() => {
    if (!drawer) return undefined;
    tree.current?.querySelector<HTMLElement>('[role="treeitem"][tabindex="0"]')?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setDrawer(false);
      button.current?.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [drawer]);
  const setTree = (shown: boolean) => {
    setFolded(!shown);
    store(TREE_KEY, shown ? "1" : "0");
  };
  const shown = phone ? drawer : !folded;

  return (
    <div className="cs-shell" data-tree={folded ? "folded" : "open"}>
      <header className="cs-header">
        <button ref={button} type="button" className="cs-menu-button" aria-label={shown ? text.tree.hide : text.tree.show} title={shown ? text.tree.hide : text.tree.show} aria-expanded={shown} aria-controls="cs-tree" onClick={() => (phone ? setDrawer(!drawer) : setTree(folded))}>
          <Menu aria-hidden />
        </button>
        <Link to="/" className="cs-brand">PBO</Link>
        <span className="cs-subtitle">{status.node ? fill(text.subtitle, { node: status.node }) : text.subtitleNoNode}</span>
        <span className="cs-space" />
        <Connection status={status} phone={phone} t={t} />
        {phone ? null : (
          <>
            {active ? (
              <Link to={`/runs/${active.run.id}`} className="cs-button cs-primary" data-see-run>{text.seeRun[active.kind]}</Link>
            ) : (
              <button type="button" className="cs-button cs-primary" onClick={backup} data-backup-now>{text.backupNow}</button>
            )}
            <button type="button" className="cs-button" onClick={() => commands.restore({})} data-restore>{text.restore}</button>
          </>
        )}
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
        />
      </header>

      {phone && drawer ? <button type="button" className="cs-backdrop" aria-label={t.shell.close} onClick={() => setDrawer(false)} /> : null}
      <nav ref={tree} id="cs-tree" className="cs-tree" aria-label={t.shell.menu} hidden={!shown}>
        <ConsoleTree t={t} language={language} onNavigate={() => setDrawer(false)} />
      </nav>

      <main ref={content} className="cs-content" data-shell-content data-scroll-area={phone ? undefined : ""} data-wide={isFullWidth(pathname) ? "" : undefined}>
        {children}
      </main>

      {phone ? (
        <div className="cs-bottom">
          <button type="button" className="cs-button" onClick={() => commands.restore({})} data-restore>{text.restore}</button>
          {active ? (
            <Link to={`/runs/${active.run.id}`} className="cs-button cs-primary" data-see-run>{text.runShort[active.kind]}</Link>
          ) : (
            <button type="button" className="cs-button cs-primary" onClick={backup} data-backup-now>{text.backupShort}</button>
          )}
        </div>
      ) : (
        <ConsoleTasks t={t} language={language} />
      )}
    </div>
  );
}

/** Whether PBO reaches Proxmox, the agent and PBS; otherwise which one does not answer. */
function Connection({ status, phone, t }: { status: ShellStatus; phone: boolean; t: TranslationDictionary }) {
  const text = consoleText(t).links;
  const down = [status.proxmoxConnected ? null : text.pve, status.pbsConnected === false ? text.pbsName : null, status.agentConnected ? null : text.agent].filter((name): name is string => name !== null);
  const names = down.length > 1 ? fill(text.and, { first: down.slice(0, -1).join(", "), last: down[down.length - 1] }) : (down[0] ?? "");
  const missing = down.length === 1 && !status.agentConnected && !status.agentKnown;
  const sentence = !down.length ? (status.pbsConnected === undefined ? text.direct : text.pbs) : missing ? text.agentMissing : fill(down.length > 1 ? text.downMany : text.downOne, { name: names, names });
  const shown = sentence.charAt(0).toUpperCase() + sentence.slice(1);
  return (
    <Link to="/integrations" className="cs-connection" title={shown} data-links={down.length ? "down" : "up"}>
      <MarkIcon mark={down.length ? "err" : "ok"} />
      <span>{phone ? (down.length ? text.downShort : text.short) : shown}</span>
    </Link>
  );
}

/** "Back up now": the disk of the page, else the next planned one, else any that is ready. */
export function useBackupNow(t: TranslationDictionary, guest?: { group: string; name: string }) {
  const text = consoleText(t);
  const { disks, status, mode, now } = useConsole();
  const { pathname } = useLocation();
  const { toast } = useToast();
  const commands = useCommands();
  const ofPage = disks.find((disk) => pathname === `/disks/${disk.id}`);
  const step = nextStep(status.events, disks, status.runs, mode, now);
  const planned = step?.disk ? findDiskBySerial(disks, disks.find((disk) => disk.id === step.disk?.id)?.serial_number ?? "") : undefined;
  const ready = useReadyDisk(status.runs, ofPage ?? planned);
  return useCallback(() => {
    if (ready) return commands.backup(ready, guest);
    toast({ tone: "warning", title: text.noDiskReady, description: step ? fill(text.noDiskReadyNext, { disk: step.diskName }) : text.noDiskReadyText, action: { label: text.attention.openDisks, href: "/disks" }, inbox: false });
  }, [ready, commands, guest, toast, text, step]);
}

/** A task has its own page here: what asks for the run window goes there. */
function useRunPages() {
  const monitor = useRunMonitor();
  const navigate = useNavigate();
  const { open, activeRunId } = monitor.state;
  const { minimize } = monitor;
  useEffect(() => {
    if (!open || activeRunId === null) return;
    minimize();
    navigate(`/runs/${activeRunId}`);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, activeRunId]);
}
