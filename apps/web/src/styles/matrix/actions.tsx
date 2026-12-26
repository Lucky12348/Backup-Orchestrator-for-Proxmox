import type { TranslationDictionary } from "../../i18n";
import type { ExternalBackupRun } from "../../types";
import { useCommands } from "../../views/commands";
import { useReadyDisk } from "../../views/disks/useReadyDisk";
import { fill } from "../../views/format";
import { matrixText } from "./text";

/** Names the disk it will write to; without a ready disk, says what is missing. */
export function BackupButton({ runs, t }: { runs: ExternalBackupRun[]; t: TranslationDictionary }) {
  const text = matrixText(t);
  const commands = useCommands();
  const disk = useReadyDisk(runs);
  return (
    <button type="button" className="mx-button mx-primary" disabled={!disk} title={disk ? undefined : text.noDiskReady} onClick={() => disk && commands.backup(disk)} data-backup={disk?.id}>
      <span>{disk ? fill(text.backupOn, { disk: disk.display_name }) : text.backup}</span>
    </button>
  );
}

export function RestoreButton({ t }: { t: TranslationDictionary }) {
  const commands = useCommands();
  return (
    <button type="button" className="mx-button" title={t.restore.button} onClick={() => commands.restore({})} data-restore-any>
      {matrixText(t).restore}
    </button>
  );
}
