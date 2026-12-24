import { CopyPlus, History, PauseCircle, Pencil, Play, PlayCircle, SkipForward, Trash2 } from "lucide-react";

import type { TranslationDictionary } from "../../i18n";
import type { ExternalDisk, ScheduledBackupEvent } from "../../types";
import type { MenuAction } from "../../ui/ActionMenu";
import { findDisk } from "../disks/diskProfile";
import { fill } from "../format";
import { momentLabel, rotationOf, type Lang } from "./calendarModel";

export interface PlanningCommands {
  runNow: (event: ScheduledBackupEvent) => unknown;
  edit: (event: ScheduledBackupEvent) => unknown;
  duplicate: (event: ScheduledBackupEvent) => unknown;
  /** `at` = the occurrence shown to the operator. */
  skip: (event: ScheduledBackupEvent, at: string) => unknown;
  openRun: (runId: number) => unknown;
  toggle: (event: ScheduledBackupEvent) => unknown;
  remove: (event: ScheduledBackupEvent) => unknown;
}

export interface PlanningMenuContext {
  disks: readonly ExternalDisk[];
  tz: string;
  lang: Lang;
  t: TranslationDictionary;
  commands: PlanningCommands;
}

/** The actions of a planning (Phase 8.1): the same on its calendar events, in
 * the detail card and in "My plannings". Impossible = disabled, with the reason. */
export function planningMenu(event: ScheduledBackupEvent, { disks, tz, lang, t, commands }: PlanningMenuContext): MenuAction[] {
  const menu = t.menu.event;
  const running = event.active_run?.status === "running" ? menu.running : undefined;
  const inactive = event.enabled ? undefined : menu.inactive;
  const rotation = rotationOf(event).map((serial) => ({ serial, disk: findDisk(disks, { serial }) }));
  const unplugged = rotation.some(({ disk }) => disk?.connected)
    ? undefined
    : fill(menu.plugFirst, { disk: rotation.map(({ serial, disk }) => disk?.display_name ?? serial).join(menu.or) });
  const noStart = inactive ?? running ?? unplugged;
  const at = event.skip_occurrence_at;
  const moment = at ? momentLabel(at, tz, lang) : "";
  const lastRun = event.last_backup_run_id;
  return [
    { key: "run_now", label: menu.runNow, icon: Play, disabled: Boolean(noStart), hint: noStart, onSelect: () => commands.runNow(event) },
    { key: "edit", label: menu.edit, icon: Pencil, onSelect: () => commands.edit(event) },
    { key: "duplicate", label: menu.duplicate, icon: CopyPlus, onSelect: () => commands.duplicate(event) },
    {
      key: "skip",
      label: menu.skip,
      icon: SkipForward,
      disabled: !at,
      hint: at ? moment : inactive ?? menu.nothingToSkip,
      confirm: { title: fill(menu.skipTitle, { title: event.title }), description: fill(menu.skipText, { date: moment }), confirmLabel: menu.skipConfirm },
      onSelect: () => at && commands.skip(event, at),
    },
    {
      key: "last_run",
      label: menu.lastRun,
      icon: History,
      disabled: !lastRun,
      hint: lastRun ? undefined : menu.noRun,
      onSelect: () => lastRun && commands.openRun(lastRun),
    },
    {
      key: "toggle",
      label: event.enabled ? menu.disable : menu.enable,
      icon: event.enabled ? PauseCircle : PlayCircle,
      confirm: event.enabled ? { title: fill(menu.disableTitle, { title: event.title }), description: menu.disableText, confirmLabel: menu.disable } : undefined,
      onSelect: () => commands.toggle(event),
    },
    {
      key: "delete",
      label: menu.delete,
      icon: Trash2,
      danger: true,
      disabled: Boolean(running),
      hint: running,
      confirm: { title: t.planningV2.dialog.deleteTitle, description: t.planningV2.dialog.deleteText, confirmLabel: menu.delete },
      onSelect: () => commands.remove(event),
    },
  ];
}
