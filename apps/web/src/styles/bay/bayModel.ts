// Interface style "bay": what goes where, and how tall. Pure (node:test), no React.

// --- Disks: in the bay (plugged in) or on the shelf --------------------------------

const MIN_HEIGHT = 200;
const MAX_HEIGHT = 330;

/** Height of a disk from its capacity: 230 px for 1 TB, 35 px more each time it
 *  doubles, within limits (a 64 GB stick stays readable, 20 TB stays on screen). */
export function diskHeight(capacityGb: number | null | undefined): number {
  if (!capacityGb || capacityGb <= 0) return MIN_HEIGHT;
  return Math.round(Math.min(MAX_HEIGHT, Math.max(MIN_HEIGHT, 230 + 35 * Math.log2(capacityGb / 931))));
}

/** The place written once when every disk of the shelf is kept there. */
export function sharedPlace(places: readonly (string | null | undefined)[]): string | null {
  const [first] = places;
  return first && places.every((place) => place === first) ? first : null;
}

// --- Details panel ---------------------------------------------------------------------

export const PANEL = { min: 260, max: 560, initial: 320 } as const;

export function panelWidth(value: unknown): number {
  const width = Number(value);
  return Number.isFinite(width) && width > 0 ? Math.round(Math.min(PANEL.max, Math.max(PANEL.min, width))) : PANEL.initial;
}
