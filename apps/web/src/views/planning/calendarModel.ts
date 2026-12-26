// Planning calendar (docs/design/mockups/planning.html): periods, grids,
// event placement, time zone maths, recurrence sentence. Pure (node:test).
//
// Every date shown is in the PLANNING time zone (the app TIMEZONE setting,
// returned by /planning/agenda), whatever the browser's zone is.

export type Lang = "fr" | "en";
export type CalendarView = "day" | "week" | "month" | "year";
export type ItemKind = "external" | "monthly" | "manual" | "proxmox";
export type ItemStatus =
  | "planned"
  | "waiting_disk"
  | "to_confirm"
  | "waiting"
  | "running"
  | "success"
  | "failed"
  | "missed"
  | "cancelled"
  /** Its source datastore no longer exists on PBS (Phase 6c). */
  | "blocked";

export const VIEWS: readonly CalendarView[] = ["day", "week", "month", "year"];
export const KINDS: readonly ItemKind[] = ["external", "monthly", "manual", "proxmox"];

/** Filters of the calendar. Without PBS, "monthly" only means a planning repeated every month: no filter when there is none. */
export function shownKinds(direct: boolean, events: readonly { recurrence_type?: string | null }[], items: readonly { kind: ItemKind }[]): readonly ItemKind[] {
  const monthly = events.some((event) => event.recurrence_type === "monthly") || items.some((item) => item.kind === "monthly");
  return direct && !monthly ? KINDS.filter((kind) => kind !== "monthly") : KINDS;
}

export interface AgendaItem {
  id: string;
  kind: ItemKind;
  title: string | null;
  starts_at: string;
  ends_at: string;
  scheduled_for: string | null;
  window_ends_at: string | null;
  status: ItemStatus;
  event_id: number | null;
  planning_run_id: number | null;
  backup_run_id: number | null;
  disk_serial: string | null;
  disk_label: string | null;
  progress_percent: number | null;
  message: string | null;
  read_only: boolean;
  /** Proxmox jobs: their id and comment (shown in the details only). */
  job_id?: string | null;
  job_comment?: string | null;
}

/** A calendar day, independent of any time zone. */
export interface Day {
  y: number;
  m: number; // 1-12
  d: number;
}

export const DAY_MS = 24 * 3600 * 1000;

// --- Time zone maths ---------------------------------------------------------------

const partsCache = new Map<string, Intl.DateTimeFormat>();
function formatter(tz: string): Intl.DateTimeFormat {
  let value = partsCache.get(tz);
  if (!value) {
    value = new Intl.DateTimeFormat("en-US", {
      timeZone: tz,
      hourCycle: "h23",
      year: "numeric",
      month: "numeric",
      day: "numeric",
      hour: "numeric",
      minute: "numeric",
      second: "numeric",
    });
    partsCache.set(tz, value);
  }
  return value;
}

export interface ZonedParts extends Day {
  h: number;
  min: number;
  /** 0 = Monday … 6 = Sunday */
  weekday: number;
}

export function zoned(date: Date, tz: string): ZonedParts {
  const parts = Object.fromEntries(formatter(tz).formatToParts(date).map((part) => [part.type, part.value]));
  const y = Number(parts.year);
  const m = Number(parts.month);
  const d = Number(parts.day);
  return { y, m, d, h: Number(parts.hour) % 24, min: Number(parts.minute), weekday: weekdayOf({ y, m, d }) };
}

function offsetMs(instant: number, tz: string): number {
  const minute = Math.floor(instant / 60000) * 60000;
  const p = zoned(new Date(minute), tz);
  return Date.UTC(p.y, p.m - 1, p.d, p.h, p.min) - minute;
}

/** Wall time in `tz` → the UTC instant (a time skipped by DST moves forward). */
export function zonedToUtc(day: Day, h: number, min: number, tz: string): Date {
  const guess = Date.UTC(day.y, day.m - 1, day.d, h, min);
  const first = guess - offsetMs(guess, tz);
  const second = guess - offsetMs(first, tz);
  return new Date(second);
}

// --- Calendar days -------------------------------------------------------------------

export function weekdayOf(day: Day): number {
  return (new Date(Date.UTC(day.y, day.m - 1, day.d)).getUTCDay() + 6) % 7;
}

export function addDays(day: Day, n: number): Day {
  const date = new Date(Date.UTC(day.y, day.m - 1, day.d) + n * DAY_MS);
  return { y: date.getUTCFullYear(), m: date.getUTCMonth() + 1, d: date.getUTCDate() };
}

export function addMonths(day: Day, n: number): Day {
  const total = day.y * 12 + (day.m - 1) + n;
  const y = Math.floor(total / 12);
  const m = (total % 12) + 1;
  return { y, m, d: Math.min(day.d, daysInMonth(y, m)) };
}

export function daysInMonth(y: number, m: number): number {
  return new Date(Date.UTC(y, m, 0)).getUTCDate();
}

export const sameDay = (a: Day, b: Day) => a.y === b.y && a.m === b.m && a.d === b.d;
export const dayKey = (day: Day) => `${day.y}-${String(day.m).padStart(2, "0")}-${String(day.d).padStart(2, "0")}`;

export function today(now: Date, tz: string): Day {
  const p = zoned(now, tz);
  return { y: p.y, m: p.m, d: p.d };
}

export function weekStart(day: Day): Day {
  return addDays(day, -weekdayOf(day));
}

/** Days shown by a view (week starts on Monday). Month: 6 rows trimmed to 5 when possible. */
export function visibleDays(view: CalendarView, anchor: Day): Day[] {
  if (view === "day") return [anchor];
  if (view === "week") return Array.from({ length: 7 }, (_, i) => addDays(weekStart(anchor), i));
  if (view === "month") return monthGrid(anchor.y, anchor.m);
  return Array.from({ length: 12 }, (_, i) => ({ y: anchor.y, m: i + 1, d: 1 }));
}

export function monthGrid(y: number, m: number): Day[] {
  const start = weekStart({ y, m, d: 1 });
  const cells = Array.from({ length: 42 }, (_, i) => addDays(start, i));
  return cells.slice(35).every((day) => day.m !== m) ? cells.slice(0, 35) : cells;
}

/** UTC range fetched for a view (whole days in the planning zone). */
export function viewRange(view: CalendarView, anchor: Day, tz: string): { start: Date; end: Date } {
  let first: Day;
  let last: Day;
  if (view === "year") {
    first = weekStart({ y: anchor.y, m: 1, d: 1 });
    last = addDays({ y: anchor.y, m: 12, d: 31 }, 7);
  } else {
    const days = visibleDays(view, anchor);
    first = days[0];
    last = days[days.length - 1];
  }
  return { start: zonedToUtc(first, 0, 0, tz), end: zonedToUtc(addDays(last, 1), 0, 0, tz) };
}

export function stepAnchor(view: CalendarView, anchor: Day, direction: 1 | -1): Day {
  if (view === "day") return addDays(anchor, direction);
  if (view === "week") return addDays(anchor, 7 * direction);
  if (view === "month") return addMonths({ ...anchor, d: 1 }, direction);
  return { y: anchor.y + direction, m: anchor.m, d: 1 };
}

const LOCALE = { fr: "fr-FR", en: "en-GB" };

function monthName(m: number, lang: Lang, style: "long" | "short" = "long"): string {
  return new Intl.DateTimeFormat(LOCALE[lang], { month: style, timeZone: "UTC" }).format(new Date(Date.UTC(2026, m - 1, 1)));
}

export function weekdayName(weekday: number, lang: Lang, style: "long" | "short" | "narrow" = "short"): string {
  // 2026-11-16 is a Monday.
  return new Intl.DateTimeFormat(LOCALE[lang], { weekday: style, timeZone: "UTC" }).format(new Date(Date.UTC(2026, 10, 16 + weekday)));
}

const capitalize = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** "jeu. 24 déc. · 09:00", in the planning zone. */
export function momentLabel(iso: string, tz: string, lang: Lang): string {
  const p = zoned(new Date(iso), tz);
  return `${weekdayName(p.weekday, lang)} ${p.d} ${monthName(p.m, lang, "short")} · ${String(p.h).padStart(2, "0")}:${String(p.min).padStart(2, "0")}`;
}

/** "15 – 21 nov. 2026", "lundi 16 novembre 2026", "Novembre 2026", "2026". */
export function periodTitle(view: CalendarView, anchor: Day, lang: Lang): string {
  if (view === "year") return String(anchor.y);
  if (view === "month") return capitalize(`${monthName(anchor.m, lang)} ${anchor.y}`);
  if (view === "day") {
    return capitalize(`${weekdayName(weekdayOf(anchor), lang, "long")} ${anchor.d} ${monthName(anchor.m, lang)} ${anchor.y}`);
  }
  const start = weekStart(anchor);
  const end = addDays(start, 6);
  if (start.m === end.m) return `${start.d} – ${end.d} ${monthName(end.m, lang, "short")} ${end.y}`;
  return `${start.d} ${monthName(start.m, lang, "short")} – ${end.d} ${monthName(end.m, lang, "short")} ${end.y}`;
}

// --- Items --------------------------------------------------------------------------------

export function itemDay(item: AgendaItem, tz: string): Day {
  return today(new Date(item.starts_at), tz);
}

export function itemsOn(items: readonly AgendaItem[], day: Day, tz: string): AgendaItem[] {
  return items.filter((item) => sameDay(itemDay(item, tz), day)).sort((a, b) => a.starts_at.localeCompare(b.starts_at));
}

export function filterKinds(items: readonly AgendaItem[], hidden: ReadonlySet<ItemKind>): AgendaItem[] {
  return items.filter((item) => !hidden.has(item.kind));
}

export interface Placed {
  item: AgendaItem;
  /** Minutes since midnight (planning zone) and duration, for the time grid. */
  top: number;
  height: number;
  lane: number;
  lanes: number;
}

// Minutes: two readable lines in the time grid (34 px per hour).
const MIN_HEIGHT = 60;

/** At most this many side-by-side columns; the rest goes into a "+N" chip. */
export const MAX_LANES = 3;

export interface Overflow {
  top: number;
  height: number;
  lane: number;
  lanes: number;
  items: AgendaItem[];
}

/**
 * Google-Calendar-like layout of one day: overlapping items side by side
 * (readable minimum width), beyond MAX_LANES columns the extra items are
 * grouped in a "+N" chip (last column) that opens their list.
 */
export function layoutDay(items: readonly AgendaItem[], day: Day, tz: string): { placed: Placed[]; overflow: Overflow[] } {
  const all = placeDay(items, day, tz);
  const placed: Placed[] = [];
  const overflow: Overflow[] = [];
  const byGroup = new Map<string, Placed[]>();
  // placeDay gives every item of an overlapping group the same `lanes`; group by
  // connected time ranges again to build the overflow chips.
  let groupKey = 0;
  let groupEnd = -1;
  for (const entry of all) {
    if (entry.top >= groupEnd) groupKey += 1;
    groupEnd = Math.max(groupEnd, entry.top + entry.height);
    const key = String(groupKey);
    byGroup.set(key, [...(byGroup.get(key) ?? []), entry]);
  }
  for (const group of byGroup.values()) {
    if (group[0].lanes <= MAX_LANES) {
      placed.push(...group);
      continue;
    }
    const hidden = group.filter((entry) => entry.lane >= MAX_LANES - 1);
    for (const entry of group) if (entry.lane < MAX_LANES - 1) placed.push({ ...entry, lanes: MAX_LANES });
    const top = Math.min(...hidden.map((entry) => entry.top));
    const end = Math.max(...hidden.map((entry) => entry.top + entry.height));
    overflow.push({ top, height: Math.max(MIN_HEIGHT, end - top), lane: MAX_LANES - 1, lanes: MAX_LANES, items: hidden.map((entry) => entry.item) });
  }
  return { placed, overflow };
}

/** Minutes since midnight → the hour slot under the pointer ("+ 14:00"). */
export function hourLabel(hour: number): string {
  return `${String(Math.max(0, Math.min(23, hour))).padStart(2, "0")}:00`;
}

/** Time-grid placement of one day's items; overlapping items share the width. */
export function placeDay(items: readonly AgendaItem[], day: Day, tz: string): Placed[] {
  const dayStart = zonedToUtc(day, 0, 0, tz).getTime();
  const dayEnd = zonedToUtc(addDays(day, 1), 0, 0, tz).getTime();
  const placed: Placed[] = itemsOn(items, day, tz).map((item) => {
    const start = Math.max(new Date(item.starts_at).getTime(), dayStart);
    const end = Math.min(Math.max(new Date(item.ends_at).getTime(), start + 15 * 60000), dayEnd);
    const local = zoned(new Date(start), tz);
    return { item, top: local.h * 60 + local.min, height: Math.max(MIN_HEIGHT, (end - start) / 60000), lane: 0, lanes: 1 };
  });
  const groups: Placed[][] = [];
  let current: Placed[] = [];
  let currentEnd = -1;
  for (const entry of placed) {
    if (entry.top >= currentEnd && current.length) {
      groups.push(current);
      current = [];
    }
    current.push(entry);
    currentEnd = Math.max(currentEnd, entry.top + entry.height);
  }
  if (current.length) groups.push(current);
  for (const group of groups) {
    const laneEnds: number[] = [];
    for (const entry of group) {
      const lane = laneEnds.findIndex((end) => end <= entry.top);
      entry.lane = lane === -1 ? laneEnds.length : lane;
      laneEnds[entry.lane] = entry.top + entry.height;
    }
    for (const entry of group) entry.lanes = laneEnds.length;
  }
  return placed;
}

/** Red "now" line: minutes since midnight in the planning zone, if `day` is today. */
export function nowMinutes(now: Date, day: Day, tz: string): number | null {
  const p = zoned(now, tz);
  return sameDay(p, day) ? p.h * 60 + p.min : null;
}

export type Tone = "planned" | "plannedMonthly" | "plannedManual" | "proxmox" | "success" | "failed" | "running" | "confirm" | "blocked" | "muted";

export function itemTone(item: AgendaItem): Tone {
  switch (item.status) {
    case "running":
      return "running";
    case "success":
      return item.kind === "proxmox" ? "proxmox" : "success";
    case "failed":
    case "missed":
      return "failed";
    case "to_confirm":
      return "confirm";
    case "blocked":
      return "blocked";
    case "cancelled":
      return "muted";
    default:
      return item.kind === "proxmox" ? "proxmox" : item.kind === "monthly" ? "plannedMonthly" : item.kind === "manual" ? "plannedManual" : "planned";
  }
}

export type ItemAction = "follow" | "run_now" | "report" | "edit" | "confirm" | "cancel";

/** Buttons of the detail panel (mockup: Suivre en direct / Lancer maintenant / Voir le rapport / Modifier). */
export function itemActions(item: AgendaItem): ItemAction[] {
  if (item.read_only) return [];
  const actions: ItemAction[] = [];
  if (item.status === "to_confirm" && item.planning_run_id) actions.push("confirm", "cancel");
  if (item.status === "running" && item.backup_run_id) actions.push("follow");
  else if ((item.status === "success" || item.status === "failed" || item.status === "cancelled") && item.backup_run_id) actions.push("report");
  else if (item.event_id && (item.status === "planned" || item.status === "waiting_disk" || item.status === "missed")) actions.push("run_now");
  if (item.event_id) actions.push("edit");
  return actions;
}

// --- "My plannings" (Phase 8.1) ------------------------------------------------------------

/** Disks of a planning, in the order of the rotation. */
export function rotationOf(event: { disk_serial: string; rotation_disk_serials?: string[] | null }): string[] {
  return event.rotation_disk_serials?.length ? event.rotation_disk_serials : [event.disk_serial];
}

/** The same disks from the one expected next: the list shows them after the next date. */
export function rotationFromNext(event: Parameters<typeof rotationOf>[0] & { next_disk_serial: string | null }): string[] {
  const serials = rotationOf(event);
  const next = Math.max(0, serials.indexOf(event.next_disk_serial ?? ""));
  return [...serials.slice(next), ...serials.slice(0, next)];
}

type Listed = { title: string; enabled: boolean; next_occurrence_at: string | null };

/** Active first, by next date (without a date last); then the inactive ones by name. */
export function sortPlannings<T extends Listed>(events: readonly T[]): T[] {
  const key = (event: T) => (event.enabled ? event.next_occurrence_at ?? "9998" : "9999");
  return [...events].sort((a, b) => key(a).localeCompare(key(b)) || a.title.localeCompare(b.title, undefined, { numeric: true }));
}

/** Hour of a planning added from a day of the month view. */
export const DEFAULT_HOUR = 9;

// --- Planning form (create / edit dialog) ------------------------------------------------

export type Recurrence = "once" | "daily" | "weekly" | "monthly";

export interface EventLike {
  title: string;
  enabled: boolean;
  disk_serial: string;
  rotation_disk_serials?: string[] | null;
  vm_groups?: string[] | null;
  datastore: string;
  recurrence_type: Recurrence;
  recurrence_config: Record<string, unknown> | null;
  window_starts_at: string;
  window_duration_minutes: number;
  start_mode: "auto_on_disk_detected" | "manual_confirmation";
  auto_eject_after_success: boolean;
}

/** Click on an empty slot → creation pre-filled with that day and hour. */
export function slotStart(day: Day, hour: number, tz: string): Date {
  return zonedToUtc(day, Math.max(0, Math.min(23, hour)), 0, tz);
}

/** iCal subscription / download URL with the export options. */
export function feedUrl(base: string, options: { history: boolean; proxmox: boolean; download?: boolean }): string {
  const url = new URL(base);
  if (options.history) url.searchParams.set("history", "true");
  else url.searchParams.delete("history");
  if (options.proxmox) url.searchParams.set("proxmox", "true");
  else url.searchParams.delete("proxmox");
  if (options.download) url.searchParams.set("download", "true");
  return url.toString();
}
