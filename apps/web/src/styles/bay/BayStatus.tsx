import { useEffect, useState } from "react";
import { AlertTriangle, Check } from "lucide-react";
import { Link } from "react-router-dom";

import { getAbout } from "../../api";
import type { Language, TranslationDictionary } from "../../i18n";
import { CancelRunButton } from "../../runs/CancelRun";
import { useRunMonitor } from "../../runs/RunMonitor";
import { useActiveRun } from "../../runs/useActiveRun";
import { formatPercent } from "../../units";
import { useNow } from "../../ui/useNow";
import { nextRotation } from "../../views/dashboard/dashboardModel";
import { useDiskDirectory } from "../../views/disks/DiskTag";
import { fill, formatDay, formatTime } from "../../views/format";
import type { ShellStatus } from "../types";
import { bayText } from "./text";

/** The line at the bottom: connections, next rotation or task in progress, version. */
export function BayStatus({ status, language, t }: { status: ShellStatus; language: Language; t: TranslationDictionary }) {
  const text = bayText(t);
  const now = useNow();
  const disks = useDiskDirectory();
  const monitor = useRunMonitor();
  const active = useActiveRun(t);
  const [version, setVersion] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    getAbout().then(
      (about) => !cancelled && setVersion(about.version),
      () => undefined, // the connection toast says it
    );
    return () => {
      cancelled = true;
    };
  }, []);

  const links = [
    { name: text.names.pve, ok: status.proxmoxConnected },
    ...(status.pbsConnected === undefined ? [] : [{ name: text.names.pbs, ok: status.pbsConnected }]),
    { name: text.names.agent, ok: status.agentConnected },
  ];
  const down = links.filter((link) => !link.ok);
  const list = (names: string[]) => (names.length < 2 ? names.join("") : fill(text.and, { first: names.slice(0, -1).join(", "), last: names[names.length - 1] }));
  const rotation = nextRotation(status.events, disks, now);

  return (
    <footer className="bay-status" data-running={active ? "" : undefined}>
      <Link to="/integrations" className="bay-status-link" data-links={down.length ? "down" : "ok"}>
        {down.length ? <AlertTriangle aria-hidden /> : <Check aria-hidden />}
        {down.length ? fill(text.down, { names: list(down.map((link) => link.name)) }) : fill(text.connected, { names: list(links.map((link) => link.name)) })}
      </Link>
      {active ? (
        <span className="bay-status-run">
          <button type="button" onClick={() => monitor.openRun(active.run.id)} title={t.runModal.open} data-status-run={active.run.id}>
            {fill(text.status[active.kind], { disk: active.disk, pct: formatPercent(active.percent, language) })}
          </button>
          <CancelRunButton run={active.run} t={t} onDone={monitor.refresh} compact />
        </span>
      ) : (
        <Link to="/planning" className="bay-status-link bay-status-next">
          {rotation
            ? fill(text.next, { when: fill(text.at, { day: formatDay(rotation.at, language).toLowerCase(), time: formatTime(rotation.at, language) }), disk: rotation.diskLabel })
            : text.noRotation}
        </Link>
      )}
      {version ? (
        <Link to="/settings#about" className="bay-status-link bay-status-version">
          {fill(text.versionLabel, { version })}
        </Link>
      ) : null}
    </footer>
  );
}
