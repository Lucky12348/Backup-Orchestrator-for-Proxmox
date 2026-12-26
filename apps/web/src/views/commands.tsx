import { createContext, useContext, type ReactNode } from "react";

import type { ExternalDisk } from "../types";
import type { RestoreTarget } from "./restore/restoreModel";

/**
 * App-level commands the context menus of any page can run (Phase 5h): the
 * same launch dialog and eject confirmation as the Disks page buttons.
 */
export interface Commands {
  /** With `guest`: this machine only. */
  backup: (disk: ExternalDisk, guest?: { group: string; name: string }) => void;
  eject: (disk: ExternalDisk) => void;
  /** Direct mode (Phase 8.3): opens the preparation or the recovery key dialog. */
  direct: (dialog: "prepare" | "recoveryKey", disk: ExternalDisk) => void;
  /** Phase 8.5: opens the restore window, on a machine, a disk or nothing chosen. */
  restore: (target: RestoreTarget) => void;
  refresh: () => Promise<void> | void;
}

const noop: Commands = { backup: () => undefined, eject: () => undefined, direct: () => undefined, restore: () => undefined, refresh: () => undefined };
const CommandsContext = createContext<Commands>(noop);

export function CommandsProvider({ value, children }: { value: Commands; children: ReactNode }) {
  return <CommandsContext.Provider value={value}>{children}</CommandsContext.Provider>;
}

export function useCommands(): Commands {
  return useContext(CommandsContext);
}
