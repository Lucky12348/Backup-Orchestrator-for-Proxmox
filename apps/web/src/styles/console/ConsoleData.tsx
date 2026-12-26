import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { getRestoreCopies } from "../../api";
import { useBackupMode, type BackupMode } from "../../backupMode";
import type { ExternalDisk, RestoreCopy, VirtualMachine } from "../../types";
import { useNow } from "../../ui/useNow";
import { useStaleDays } from "../../views/disks/useStaleDays";
import { machineState, type MachineState } from "./consoleModel";
import type { MachineActions, ShellStatus } from "../types";

interface ConsoleData {
  disks: ExternalDisk[];
  vms: VirtualMachine[];
  status: ShellStatus;
  actions: MachineActions;
  mode: BackupMode;
  staleDays: number;
  now: Date;
  stateOf: (vm: VirtualMachine) => MachineState;
}

const ConsoleContext = createContext<ConsoleData | null>(null);

/** What the shell knows, for the tree and every page of the style. */
export function ConsoleDataProvider({ children, ...given }: { children: ReactNode; disks: ExternalDisk[]; vms: VirtualMachine[]; status: ShellStatus; actions: MachineActions }) {
  const mode = useBackupMode();
  const staleDays = useStaleDays();
  const now = useNow();
  return <ConsoleContext.Provider value={{ ...given, mode, staleDays, now, stateOf: (vm) => machineState(vm, mode, staleDays, now) }}>{children}</ConsoleContext.Provider>;
}

export function useConsole(): ConsoleData {
  const data = useContext(ConsoleContext);
  if (!data) throw new Error("useConsole outside ConsoleShell");
  return data;
}

/** Every backup PBO can list, newest first. Null until it is read. */
export function useCopies(): { copies: RestoreCopy[] | null; failed: boolean } {
  const { vms } = useConsole();
  const [state, setState] = useState<{ copies: RestoreCopy[] | null; failed: boolean }>({ copies: null, failed: false });
  // `vms` changes when a backup ends: its new versions are then there too.
  useEffect(() => {
    let cancelled = false;
    getRestoreCopies().then(
      (result) => !cancelled && setState({ copies: [...result].sort((a, b) => (b.at ?? "").localeCompare(a.at ?? "")), failed: false }),
      () => !cancelled && setState((current) => ({ ...current, failed: true })),
    );
    return () => {
      cancelled = true;
    };
  }, [vms]);
  return state;
}
