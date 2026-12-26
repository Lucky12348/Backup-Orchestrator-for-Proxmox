import type { ComponentType, ReactNode } from "react";

import type { Language, TranslationDictionary } from "../i18n";
import type { DiskAlert } from "../api";
import type { BackupMode } from "../backupMode";
import type { ExternalBackupRun, ExternalDisk, ProxmoxBackupJob, ScheduledBackupEvent, VirtualMachine } from "../types";
import type { ThemeChoice } from "../ui/appearance";
import type { DiskSheetViewProps } from "../views/disks/DiskSheetView";
import type { DisksViewProps } from "../views/disks/DisksView";
import type { DashboardViewProps } from "../views/dashboard/useDashboard";
import type { ResourcesViewProps } from "../views/resources/useResources";

/** What PBO knows whatever the page: for the parts of a shell that show it. */
export interface ShellStatus {
  proxmoxConnected: boolean;
  agentConnected: boolean;
  /** Undefined: no PBS in this installation (direct mode). */
  pbsConnected?: boolean;
  events: ScheduledBackupEvent[];
  runs: ExternalBackupRun[];
  alerts: DiskAlert[];
  jobs: ProxmoxBackupJob[];
  /** The Proxmox node PBO runs for, when it is known. */
  node: string | null;
  /** The host agent already talked to PBO once. */
  agentKnown: boolean;
}

/** What a machine's menu can change. */
export interface MachineActions {
  onIgnore: (vm: VirtualMachine, ignored: boolean) => Promise<void> | void;
  onJobSelection: (jobId: string, vmids: number[]) => Promise<void> | void;
}

export interface ShellProps {
  children: ReactNode;
  t: TranslationDictionary;
  language: Language;
  onLanguageChange: (language: Language) => void;
  themePreference: ThemeChoice;
  onThemeCycle: () => void;
  onThemeChange: (preference: ThemeChoice) => void;
  newDisks: number;
  /** Settings › Appearance › Side menu: icons only (computers). */
  collapsed?: boolean;
  disks: ExternalDisk[];
  vms: VirtualMachine[];
  status: ShellStatus;
  actions: MachineActions;
}

export interface PageProps {
  language: Language;
  t: TranslationDictionary;
  onChanged: () => Promise<void> | void;
}

/** Pages a style may bring of its own. Without them: the shared disk pages, the
 *  run window, and the list of machines. */
export interface StylePages {
  /** /machines/:vmid */
  Machine: ComponentType<PageProps>;
  /** /disks */
  Disks: ComponentType<DisksViewProps>;
  /** /disks/:id */
  Disk: ComponentType<DiskSheetViewProps & DisksViewProps>;
  /** /runs/:id, instead of the run window */
  Run: ComponentType<PageProps>;
}

/** The code of a style, loaded only when it is in use. */
export interface StyleModule {
  Shell: ComponentType<ShellProps>;
  Dashboard: ComponentType<DashboardViewProps>;
  Resources: ComponentType<ResourcesViewProps>;
  pages?: StylePages;
  /** The words of the style, when it does not use the common ones. */
  words?: (language: Language, mode: BackupMode) => TranslationDictionary;
}

export interface StyleDefinition {
  load: () => Promise<{ default: StyleModule }>;
  /** Drawing of the style in Settings: always loaded, so no image and no import of the style. */
  Preview: ComponentType<{ t: TranslationDictionary }>;
  /** Settings › Appearance › Accent colour applies to this style. */
  accents: boolean;
  /** The menu is at the side: Settings › Appearance › Side menu applies. */
  sideMenu: boolean;
  /** Colours of the loading screen, before the style is there. */
  splash: Record<"light" | "dark", Splash>;
}

export interface Splash {
  background: string;
  color: string;
  accent: string;
  font: string;
}
