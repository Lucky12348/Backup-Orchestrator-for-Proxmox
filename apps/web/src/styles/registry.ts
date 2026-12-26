import { BayPreview } from "./bay/Preview";
import { ClassicPreview } from "./classic/Preview";
import { ConsolePreview } from "./console/Preview";
import { MatrixPreview } from "./matrix/Preview";
import { PhrasePreview } from "./phrase/Preview";
import type { UiStyle } from "./styleModel";
import type { StyleDefinition } from "./types";

const CONSOLE_FONT = 'Arial, "Liberation Sans", Helvetica, sans-serif';
const BAY_FONT = '"Archivo Variable", "Arial Narrow", Arial, sans-serif';
const MATRIX_FONT = '"Hanken Grotesk Variable", Arial, sans-serif';
const PHRASE_FONT = '"Schibsted Grotesk Variable", Arial, sans-serif';
const CLASSIC_SPLASH = { background: "#0D1117", color: "#A3A6AE", accent: "#8DB3DB", font: '"Geist Variable", ui-sans-serif, system-ui, sans-serif' };

/** One entry per style (docs/DESIGN.md, "Add a style"). */
export const STYLES: Record<UiStyle, StyleDefinition> = {
  console: {
    load: () => import("./console"),
    Preview: ConsolePreview,
    accents: false,
    sideMenu: true,
    splash: {
      light: { background: "#FFFFFF", color: "#55606A", accent: "#1A66B3", font: CONSOLE_FONT },
      dark: { background: "#1C2124", color: "#A9B3BB", accent: "#7DB3E8", font: CONSOLE_FONT },
    },
  },
  bay: {
    load: () => import("./bay"),
    Preview: BayPreview,
    accents: false,
    sideMenu: true,
    splash: {
      light: { background: "#E3E8E9", color: "#4A5659", accent: "#14191C", font: BAY_FONT },
      dark: { background: "#171D20", color: "#A9B6B8", accent: "#EDF2F2", font: BAY_FONT },
    },
  },
  matrix: {
    load: () => import("./matrix"),
    Preview: MatrixPreview,
    accents: false,
    sideMenu: true,
    splash: {
      light: { background: "#F4F8F6", color: "#48605C", accent: "#0B5C49", font: MATRIX_FONT },
      dark: { background: "#0E1A1B", color: "#9DB3AF", accent: "#8FE3C0", font: MATRIX_FONT },
    },
  },
  phrase: {
    load: () => import("./phrase"),
    Preview: PhrasePreview,
    accents: false,
    sideMenu: false,
    splash: {
      light: { background: "#FFFFFF", color: "#5A5563", accent: "#1A1720", font: PHRASE_FONT },
      dark: { background: "#16141B", color: "#B4AFBE", accent: "#F4F2F7", font: PHRASE_FONT },
    },
  },
  classic: {
    load: () => import("./classic"),
    Preview: ClassicPreview,
    accents: true,
    sideMenu: true,
    // Always dark, whatever the theme.
    splash: { light: CLASSIC_SPLASH, dark: CLASSIC_SPLASH },
  },
};
