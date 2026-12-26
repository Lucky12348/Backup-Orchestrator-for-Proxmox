import { ArchiveRestore, CalendarPlus, Play, ScrollText, ShieldCheck } from "lucide-react";
import { Link } from "react-router-dom";

import { useBackupMode } from "../../backupMode";
import type { TranslationDictionary } from "../../i18n";
import { CancelRunButton } from "../../runs/CancelRun";
import { useRunMonitor } from "../../runs/RunMonitor";
import type { ExternalBackupRun, ExternalDisk } from "../../types";
import { useCommands } from "../../views/commands";
import { useDiskDirectory } from "../../views/disks/DiskTag";
import { diskMenuKeys, useDiskMenu } from "../../views/disks/diskMenu";
import { fill } from "../../views/format";
import { bayText } from "./text";
import { useActiveRun } from "./useActiveRun";

/** The disk the toolbar acts on: the selected one when it is ready, else the first that is. */
function useReadyDisk(runs: readonly ExternalBackupRun[], preferred?: ExternalDisk): ExternalDisk | undefined {
  const disks = useDiskDirectory();
  const mode = useBackupMode();
  const ready = (disk: ExternalDisk) => diskMenuKeys(disk, runs, mode).some(({ key, disabled }) => key === "backup" && !disabled);
  return preferred && ready(preferred) ? preferred : disks.find(ready);
}

export function BackupButton({ runs, selected, t }: { runs: ExternalBackupRun[]; selected?: ExternalDisk; t: TranslationDictionary }) {
  const text = bayText(t);
  const commands = useCommands();
  const disk = useReadyDisk(runs, selected);
  const label = disk ? fill(text.onDisk, { action: text.backup, disk: disk.display_name }) : text.noDiskReady;
  return (
    <button type="button" className="bay-button bay-primary" disabled={!disk} title={label} onClick={() => disk && commands.backup(disk)} data-bay-backup={disk?.id}>
      <Play aria-hidden />
      {text.backup}
    </button>
  );
}

export function RestoreButton({ t }: { t: TranslationDictionary }) {
  const commands = useCommands();
  return (
    <button type="button" className="bay-button" title={t.restore.button} onClick={() => commands.restore({})} data-restore-any>
      <ArchiveRestore aria-hidden />
      {bayText(t).restore}
    </button>
  );
}

/** Toolbar of the dashboard: what can be done now, or how to follow and stop the task. */
export function DashboardActions({ runs, selected, t }: { runs: ExternalBackupRun[]; selected?: ExternalDisk; t: TranslationDictionary }) {
  const text = bayText(t);
  const monitor = useRunMonitor();
  const active = useActiveRun(t);
  const disk = useReadyDisk(runs, selected);
  const verify = useDiskMenu(disk, t, runs).find((action) => action.key === "verify");
  if (active) {
    return (
      <>
        <CancelRunButton run={active.run} t={t} onDone={monitor.refresh} className="bay-button" />
        <button type="button" className="bay-button" onClick={() => monitor.openRun(active.run.id)} data-bay-log>
          <ScrollText aria-hidden />
          {text.log}
        </button>
      </>
    );
  }
  return (
    <>
      <BackupButton runs={runs} selected={selected} t={t} />
      <RestoreButton t={t} />
      <button
        type="button"
        className="bay-button"
        disabled={!verify || verify.disabled}
        title={disk ? fill(text.onDisk, { action: text.verify, disk: disk.display_name }) : text.noDiskReady}
        onClick={() => void verify?.onSelect()}
      >
        <ShieldCheck aria-hidden />
        {text.verify}
      </button>
      <Link to="/planning" className="bay-button">
        <CalendarPlus aria-hidden />
        {text.plan}
      </Link>
    </>
  );
}
