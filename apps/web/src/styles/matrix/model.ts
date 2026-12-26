// Interface style "matrix": freshness of a copy, what is left if the server
// fails, the timeline. Pure (node:test), no React.

import { serverDate } from "../../views/format.ts";
import { daysSince, isUsable, type CopyLike } from "../../views/resources/matrixModel.ts";

// --- Freshness ----------------------------------------------------------------------

export type Freshness = "fresh" | "middle" | "old" | "none" | "unusable";

/** PBO has one threshold, the reminder of a disk (ROTATION_STALE_DAYS): from
 *  there a copy is old. Recent is the first quarter of that time. */
export function freshLimit(staleDays: number): number {
  return Math.max(1, Math.floor(staleDays / 4));
}

export function freshness(copy: CopyLike | undefined, now: Date, staleDays: number): Freshness {
  if (!copy || (!copy.newest && !copy.versions)) return "none";
  if (!isUsable(copy)) return "unusable";
  if (!copy.newest) return "middle"; // a version of an unknown date: neither recent nor late
  const days = daysSince(serverDate(copy.newest), now);
  return days >= staleDays ? "old" : days <= freshLimit(staleDays) ? "fresh" : "middle";
}

// --- "If the server fails now" --------------------------------------------------------

export interface Consequence {
  total: number;
  /** Machines without a usable copy on a disk. */
  without: string[];
  /** Newest copy of each machine: the oldest and the most recent of them. */
  from: Date | null;
  to: Date | null;
}

export function consequence(machines: readonly { name: string; ignored: boolean; external_copies?: CopyLike[] }[]): Consequence {
  const watched = machines.filter((machine) => !machine.ignored);
  const without: string[] = [];
  const dates: number[] = [];
  for (const machine of watched) {
    const copies = (machine.external_copies ?? []).filter(isUsable);
    if (!copies.length) without.push(machine.name);
    const newest = copies.flatMap((copy) => (copy.newest ? [serverDate(copy.newest).getTime()] : []));
    if (newest.length) dates.push(Math.max(...newest));
  }
  return { total: watched.length, without, from: dates.length ? new Date(Math.min(...dates)) : null, to: dates.length ? new Date(Math.max(...dates)) : null };
}

// --- Timeline -----------------------------------------------------------------------------

export const PAST_DAYS = 35;
const DAY = 24 * 3600 * 1000;

export interface MarkLike {
  id: string;
  starts_at: string;
  status: string;
}

export interface Mark<M> {
  item: M;
  /** Place on the line, in % of its width. */
  at: number;
  kind: "past" | "failed" | "missed" | "next" | "later";
  label: boolean;
}

/** Statuses of an occurrence that has not started. */
const AHEAD = new Set(["planned", "waiting_disk", "to_confirm", "waiting", "blocked"]);

/**
 * Places the backups between `PAST_DAYS` ago and a little after the next
 * rotation. Two of them never cover each other (`gap`, in %), a past one never
 * goes over "now". Dates are written where they fit (`room`, in %): the next
 * rotation first, then from the most recent to the oldest.
 */
export function timeline<M extends MarkLike>(items: readonly M[], now: Date, { gap = 1.4, room = 7 } = {}): { marks: Mark<M>[]; now: number } {
  const start = now.getTime() - PAST_DAYS * DAY;
  const time = (item: M) => serverDate(item.starts_at).getTime();
  const sorted = [...items].filter((item) => time(item) >= start).sort((a, b) => time(a) - time(b));
  const past = sorted.filter((item) => !AHEAD.has(item.status));
  const ahead = sorted.filter((item) => AHEAD.has(item.status));
  const next = ahead.find((item) => time(item) >= now.getTime()) ?? ahead[0];
  const end = Math.max(now.getTime() + 4 * DAY, next ? time(next) + 4 * DAY : 0);
  const place = (value: number) => ((value - start) / (end - start)) * 100;
  const line = place(now.getTime());
  const at = new Map<M, number>();
  let limit = line - gap;
  for (const item of [...past].reverse()) {
    const x = Math.max(0, Math.min(place(time(item)), limit));
    at.set(item, x);
    limit = x - gap;
  }
  limit = line + gap;
  for (const item of ahead) {
    if (time(item) > end) continue;
    const x = Math.max(place(time(item)), limit);
    if (x > 100 - gap) break;
    at.set(item, x);
    limit = x + gap;
  }
  const shown = sorted.filter((item) => at.has(item));
  const labelled: number[] = [];
  const named = new Set<M>();
  for (const item of [...(next && at.has(next) ? [next] : []), ...[...shown].reverse()]) {
    const x = at.get(item)!;
    if (named.has(item) || labelled.some((other) => Math.abs(other - x) < room)) continue;
    labelled.push(x);
    named.add(item);
  }
  return {
    now: line,
    marks: shown.map((item) => ({
      item,
      at: at.get(item)!,
      kind: item === next ? "next" : AHEAD.has(item.status) ? "later" : item.status === "failed" || item.status === "missed" ? item.status : "past",
      label: named.has(item),
    })),
  };
}
