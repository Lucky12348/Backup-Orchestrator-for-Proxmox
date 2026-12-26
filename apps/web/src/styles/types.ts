import type { ComponentType, ReactNode } from "react";

import type { Language, TranslationDictionary } from "../i18n";
import type { ExternalBackupRun, ExternalDisk, ScheduledBackupEvent } from "../types";
import type { ThemeChoice } from "../ui/appearance";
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
  status: ShellStatus;
}

/** The code of a style, loaded only when it is in use. */
export interface StyleModule {
  Shell: ComponentType<ShellProps>;
  Dashboard: ComponentType<DashboardViewProps>;
  Resources: ComponentType<ResourcesViewProps>;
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
