import { Activity, Bell, CalendarDays, HardDrive, LayoutDashboard, Plug, Server, SlidersHorizontal } from "lucide-react";

import type { TranslationDictionary } from "../i18n";

export interface NavEntry {
  key: keyof TranslationDictionary["nav"] | "resources";
  to: string;
  icon: typeof LayoutDashboard;
}

/** The menu: the same entries in the same order in every style. */
export const OVERVIEW: readonly NavEntry[] = [
  { key: "dashboard", to: "/", icon: LayoutDashboard },
  { key: "resources", to: "/assets", icon: Server },
  { key: "disks", to: "/disks", icon: HardDrive },
  { key: "planning", to: "/planning", icon: CalendarDays },
  { key: "activity", to: "/activity", icon: Activity },
];
export const CONFIGURATION: readonly NavEntry[] = [
  { key: "integrations", to: "/integrations", icon: Plug },
  { key: "notifications", to: "/notifications", icon: Bell },
  { key: "settings", to: "/settings", icon: SlidersHorizontal },
];

// Pages that use the whole width (the calendar); the others stop at 2200 px.
const FULL_WIDTH = ["/planning"];

export function isFullWidth(pathname: string): boolean {
  return FULL_WIDTH.some((path) => pathname.startsWith(path));
}

export function navLabel(key: NavEntry["key"], t: TranslationDictionary): string {
  return key === "resources" ? t.shell.resources : t.nav[key];
}

export function currentEntry(pathname: string): NavEntry | undefined {
  return [...OVERVIEW, ...CONFIGURATION].find((item) => (item.to === "/" ? pathname === "/" : pathname.startsWith(item.to)));
}
