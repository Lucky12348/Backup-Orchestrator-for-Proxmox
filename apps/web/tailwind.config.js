import defaultTheme from "tailwindcss/defaultTheme";

/**
 * Tailwind is limited to the new UI (first-run wizard for now) so the
 * existing pages do not change:
 * - `content` only scans the new code: no utility is generated for class
 *   names used by the legacy pages;
 * - `important: ".pbo-ui"` scopes every utility under the new UI roots (the
 *   setup wizard and AppShell v2); legacy pages rendered inside the shell sit
 *   in `.pbo-legacy`, where the scoped reset does not apply;
 * - preflight is off (a scoped reset lives in src/ui/ui.css);
 * - rem values are converted to px: the legacy styles.css sets the root
 *   font size to 14px, which would shrink every rem-based utility.
 */
const PX_PER_REM = 16;

function remToPx(value) {
  if (typeof value === "string") {
    return value.replace(/(-?\d*\.?\d+)rem\b/g, (_, n) => `${parseFloat(n) * PX_PER_REM}px`);
  }
  if (Array.isArray(value)) return value.map(remToPx);
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, remToPx(item)]));
  }
  return value;
}

const token = (name) => `rgb(var(--pbo-${name}) / <alpha-value>)`;

/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./src/setup/**/*.{ts,tsx}",
    "./src/components/ui/**/*.{ts,tsx}",
    "./src/ui/**/*.{ts,tsx}",
    "./src/shell/**/*.{ts,tsx}",
    "./src/runs/**/*.{ts,tsx}",
    // Redesigned pages (Phase 5b: dashboard, disks).
    "./src/views/**/*.{ts,tsx}",
    // The classic style is written with the utilities; the others have their own CSS.
    "./src/styles/classic/**/*.{ts,tsx}",
    "./src/pages/LoginPage.tsx",
    // Shared legacy components restyled with the new tokens (listed one by one:
    // the legacy pages' own class names must never generate utilities).
    "./src/components/LoadingBlock.tsx",
    "./src/components/ConfirmModal.tsx",
  ],
  important: ".pbo-ui",
  corePlugins: { preflight: false },
  theme: {
    spacing: remToPx(defaultTheme.spacing),
    fontSize: remToPx(defaultTheme.fontSize),
    lineHeight: remToPx(defaultTheme.lineHeight),
    maxWidth: remToPx(defaultTheme.maxWidth({ theme: () => remToPx(defaultTheme.spacing), breakpoints: () => ({}) })),
    // A style may set other radii (--pbo-radius-*).
    borderRadius: {
      none: "0px",
      sm: "var(--pbo-radius-sm, 6px)",
      DEFAULT: "var(--pbo-radius, 8px)",
      md: "var(--pbo-radius-md, 10px)",
      lg: "var(--pbo-radius-lg, 12px)",
      xl: "var(--pbo-radius-xl, 16px)",
      full: "9999px",
    },
    extend: {
      colors: {
        bg: token("bg"),
        surface: token("surface"),
        subtle: token("subtle"),
        border: { DEFAULT: token("border"), strong: token("border-strong") },
        hover: token("hover"),
        focus: token("focus"),
        console: { DEFAULT: token("console"), fg: token("console-fg") },
        fg: token("fg"),
        muted: token("muted"),
        faint: token("faint"),
        accent: { DEFAULT: token("accent"), fg: token("accent-fg"), text: token("accent-text") },
        success: { DEFAULT: token("success"), text: token("success-text") },
        warning: { DEFAULT: token("warning"), text: token("warning-text") },
        danger: { DEFAULT: token("danger"), text: token("danger-text") },
      },
      fontFamily: {
        sans: ["var(--pbo-font)", ...defaultTheme.fontFamily.sans],
        mono: ["var(--pbo-font-mono)", ...defaultTheme.fontFamily.mono],
      },
      keyframes: {
        "pbo-fade-in": { from: { opacity: "0", transform: "translateY(4px)" }, to: { opacity: "1", transform: "none" } },
        "pbo-soft-pulse": { "0%, 100%": { opacity: "1" }, "50%": { opacity: "0.35" } },
      },
      animation: { "fade-in": "pbo-fade-in 180ms ease-out", "soft-pulse": "pbo-soft-pulse 1.6s ease-in-out infinite" },
    },
  },
  plugins: [],
};
