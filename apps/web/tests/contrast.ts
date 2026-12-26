// Colours of a style, read in its CSS: a changed colour is checked (WCAG).
import assert from "node:assert/strict";

export type Rgb = [number, number, number];
export const hex = (value: string): Rgb => [1, 3, 5].map((index) => parseInt(value.slice(index, index + 2), 16)) as Rgb;

export function contrast(a: Rgb, b: Rgb): number {
  const light = (color: Rgb) => {
    const [r, g, blue] = color.map((part) => (part / 255 <= 0.04045 ? part / 255 / 12.92 : ((part / 255 + 0.055) / 1.055) ** 2.4));
    return 0.2126 * r + 0.7152 * g + 0.0722 * blue;
  };
  const [high, low] = [light(a), light(b)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
}

/** The rule that starts the CSS of this theme (dark first: light only says what changes). */
function block(css: string, style: string, theme: "dark" | "light", from = 0): string {
  const start = css.indexOf(theme === "dark" ? `.pbo-ui[data-style="${style}"] {` : `.pbo-ui[data-style="${style}"][data-theme="light"] {`, from);
  assert.ok(start >= 0, `${style} ${theme}`);
  return css.slice(start, css.indexOf("\n}", start));
}

/** Tokens of a style, without their prefix ("pbo-", "bay-", "mx-", "ph-"). */
export function styleTokens(css: string, style: string, theme: "dark" | "light"): Record<string, Rgb> {
  const found: Record<string, Rgb> = {};
  for (const [, name, r, g, b, comment] of block(css, style, theme).matchAll(/--(?:pbo|bay|mx|ph)-([\w-]+): (\d+) (\d+) (\d+);(?: \/\* (#[0-9A-F]{6}))?/g)) {
    found[name] = [Number(r), Number(g), Number(b)];
    if (comment) assert.deepEqual(hex(comment), found[name], `${theme} ${name}: the comment is another colour`);
  }
  return found;
}

/** Disk colours of a style; a style without its own light ones has the same in both themes. */
export function diskColors(css: string, style: string, theme: "dark" | "light"): Record<string, Rgb> {
  const from = css.indexOf("/* --- Disk colours");
  const end = css.indexOf("\n/* ---", from + 5);
  const part = css.slice(from, end);
  const own = theme === "light" && part.includes('[data-theme="light"] {') ? "light" : "dark";
  return Object.fromEntries([...block(part, style, own).matchAll(/\[data-disk-color="(\w+)"\] \{ --disk: (#\w{6})/g)].map((match) => [match[1], hex(match[2])]));
}
