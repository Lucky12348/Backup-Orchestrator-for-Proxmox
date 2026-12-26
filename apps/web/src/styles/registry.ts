import { BayPreview } from "./bay/Preview";
import { ClassicPreview } from "./classic/Preview";
import type { UiStyle } from "./styleModel";
import type { StyleDefinition } from "./types";

const BAY_FONT = '"Archivo Variable", "Arial Narrow", Arial, sans-serif';
const CLASSIC_SPLASH = { background: "#0D1117", color: "#A3A6AE", accent: "#8DB3DB", font: '"Geist Variable", ui-sans-serif, system-ui, sans-serif' };

/** One entry per style (docs/DESIGN.md, "Add a style"). */
export const STYLES: Record<UiStyle, StyleDefinition> = {
  bay: {
    load: () => import("./bay"),
    Preview: BayPreview,
    accents: false,
    splash: {
      light: { background: "#E3E8E9", color: "#4A5659", accent: "#14191C", font: BAY_FONT },
      dark: { background: "#171D20", color: "#A9B6B8", accent: "#EDF2F2", font: BAY_FONT },
    },
  },
  classic: {
    load: () => import("./classic"),
    Preview: ClassicPreview,
    accents: true,
    // Always dark, whatever the theme.
    splash: { light: CLASSIC_SPLASH, dark: CLASSIC_SPLASH },
  },
};
