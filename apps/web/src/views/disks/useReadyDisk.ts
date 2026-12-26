import { useBackupMode } from "../../backupMode";
import type { ExternalBackupRun, ExternalDisk } from "../../types";
import { diskMenuKeys } from "./diskMenu";
import { useDiskDirectory } from "./DiskTag";

/** The disk a "Back up" button acts on: the preferred one when it is ready, else the first that is. */
export function useReadyDisk(runs: readonly ExternalBackupRun[], preferred?: ExternalDisk): ExternalDisk | undefined {
  const disks = useDiskDirectory();
  const mode = useBackupMode();
  const ready = (disk: ExternalDisk) => diskMenuKeys(disk, runs, mode).some(({ key, disabled }) => key === "backup" && !disabled);
  return preferred && ready(preferred) ? preferred : disks.find(ready);
}
