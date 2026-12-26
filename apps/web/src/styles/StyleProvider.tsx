import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { useAuth } from "../AuthContext";
import { connectionLost } from "../connection";
import { useReconnect } from "../useConnection";
import { STYLES } from "./registry";
import { FALLBACK_STYLE, rememberedStyle, rememberStyle, type UiStyle } from "./styleModel";
import type { StyleModule } from "./types";

interface StyleValue {
  /** The style on screen. */
  style: UiStyle;
  /** Null until its code, font and colours are there: nothing is shown before. */
  module: StyleModule | null;
  /** Loads a style, then shows it. Rejects when it cannot be loaded (the current one stays). */
  apply: (style: UiStyle) => Promise<void>;
}

const StyleContext = createContext<StyleValue>({ style: FALLBACK_STYLE, module: null, apply: async () => undefined });

/** Colours of the loading screen (styles.css), before the style itself is there. */
function paintSplash(style: UiStyle | null) {
  const root = document.documentElement;
  if (style === null) {
    // A browser that never opened PBO: an empty screen, not the look of a style.
    root.dataset.splash = "unknown";
    return;
  }
  delete root.dataset.splash;
  let theme: string | null = null;
  try {
    theme = window.localStorage.getItem("pbo:theme");
  } catch {
    /* private mode */
  }
  const dark = theme === "dark" || (theme !== "light" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  for (const [key, value] of Object.entries(STYLES[style].splash[dark ? "dark" : "light"])) root.style.setProperty(`--splash-${key}`, value);
}

/** Before the first render: the loading screen in the colours of the last style, its code on the way. */
export function prepareStyle() {
  const style = rememberedStyle();
  paintSplash(style);
  if (style) void STYLES[style].load().catch(() => undefined);
}

export function StyleProvider({ children }: { children: ReactNode }) {
  const { uiStyle } = useAuth();
  const [current, setCurrent] = useState<{ style: UiStyle; module: StyleModule } | null>(null);
  const wanted = useRef<UiStyle | null>(null);

  const apply = useCallback(async (style: UiStyle) => {
    wanted.current = style;
    const module = (await STYLES[style].load()).default;
    if (wanted.current !== style) return; // another choice was made meanwhile
    rememberStyle(style);
    paintSplash(style);
    setCurrent({ style, module });
  }, []);

  const start = useCallback(() => {
    if (uiStyle) apply(uiStyle).catch(connectionLost);
  }, [uiStyle, apply]);
  useEffect(start, [start]);
  useReconnect(() => {
    if (!current) start();
  });

  const value = useMemo<StyleValue>(() => ({ style: current?.style ?? uiStyle ?? FALLBACK_STYLE, module: current?.module ?? null, apply }), [current, uiStyle, apply]);
  return <StyleContext.Provider value={value}>{children}</StyleContext.Provider>;
}

export function useUiStyle(): StyleValue {
  return useContext(StyleContext);
}
