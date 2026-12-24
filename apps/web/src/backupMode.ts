import { createContext, useContext } from "react";

/** BACKUP_MODE of this installation: "pbs", or "direct" (disk kept on the Proxmox host, Phase 8.3). */
export type BackupMode = "pbs" | "direct";

const BackupModeContext = createContext<BackupMode>("pbs");
export const BackupModeProvider = BackupModeContext.Provider;

export function useBackupMode(): BackupMode {
  return useContext(BackupModeContext);
}
