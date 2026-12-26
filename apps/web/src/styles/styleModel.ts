// Interface styles (docs/DESIGN.md), pure part (node:test).
// The value is UI_STYLE on the server (settings_service.py): keep both lists
// the same (tests/styles.test.ts checks it).

export type UiStyle = "console" | "bay" | "matrix" | "phrase" | "classic";

/** The order of the choice in Settings, the user menu and the search. */
export const UI_STYLES: readonly UiStyle[] = ["console", "bay", "matrix", "phrase", "classic"];

/** What an unknown value means, like on the server. */
export const FALLBACK_STYLE: UiStyle = "console";

export function readStyle(value: unknown): UiStyle {
  return UI_STYLES.includes(value as UiStyle) ? (value as UiStyle) : FALLBACK_STYLE;
}

const STYLE_KEY = "pbo:style";

/** The style this browser showed last: only used to load it early and to colour
 *  the first loading screen. The server decides. */
export function rememberedStyle(): UiStyle | null {
  try {
    const value = window.localStorage.getItem(STYLE_KEY);
    return value === null ? null : readStyle(value);
  } catch {
    return null;
  }
}

export function rememberStyle(style: UiStyle): void {
  try {
    window.localStorage.setItem(STYLE_KEY, style);
  } catch {
    /* private mode */
  }
}
