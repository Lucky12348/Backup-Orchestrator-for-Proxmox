import { ChevronsUpDown, LogOut, Monitor, Moon, Sun } from "lucide-react";

import { cn } from "../components/ui/utils";
import type { Language, TranslationDictionary } from "../i18n";
import { UI_STYLES } from "../styles/styleModel";
import { Popover } from "../ui/Popover";
import { useStyleChoice } from "../ui/useStyleChoice";

const THEMES = ["system", "light", "dark"] as const;
const THEME_ICON = { system: Monitor, light: Sun, dark: Moon };

/** B27: avatar + name + role; opens Language / Theme / Log out. */
export function UserMenu({
  t,
  username,
  language,
  onLanguageChange,
  themePreference,
  onThemeChange,
  onLogout,
  mini = false,
  placement = "top-start",
}: {
  t: TranslationDictionary;
  username: string;
  language: Language;
  onLanguageChange: (language: Language) => void;
  themePreference: "system" | "light" | "dark";
  onThemeChange: (preference: "system" | "light" | "dark") => void;
  onLogout: () => void;
  /** Collapsed sidebar: the avatar only. */
  mini?: boolean;
  /** Where the menu opens: above (foot of a side menu) or below (top bar). */
  placement?: "top-start" | "bottom-end";
}) {
  const option = (active: boolean) =>
    cn(
      "flex flex-1 items-center justify-center gap-1.5 rounded-md border-0 px-2 py-1.5 text-xs font-medium",
      active ? "bg-surface text-fg shadow-sm" : "bg-transparent text-muted hover:text-fg",
    );
  return (
    <Popover
      label={t.shell.userMenu}
      role="menu"
      placement={placement}
      className="w-[232px] p-2"
      triggerClassName="flex w-full min-w-0 items-center gap-2.5 rounded-lg border-0 bg-transparent px-1.5 py-2 text-left text-fg hover:bg-hover"
      trigger={
        <>
          <span className="flex h-[30px] w-[30px] flex-none items-center justify-center rounded-full bg-hover text-[13px] font-semibold">
            {username.slice(0, 1).toUpperCase()}
          </span>
          <span className={mini ? "sr-only" : "flex min-w-0 flex-1 flex-col"}>
            <span className="truncate text-[13px] font-medium">{username}</span>
            <span className="truncate text-xs text-faint">{t.shell.administrator}</span>
          </span>
          {mini ? null : <ChevronsUpDown className="h-4 w-4 flex-none text-faint" />}
        </>
      }
    >
      {(close) => (
        <div className="flex flex-col gap-2">
          <div className="flex flex-col gap-1 px-1 pt-1">
            <span className="text-[11px] font-medium uppercase tracking-[0.04em] text-faint">{t.shell.language}</span>
            <div role="group" aria-label={t.shell.language} className="flex gap-1 rounded-lg bg-subtle p-[3px]">
              {(["fr", "en"] as const).map((code) => (
                <button
                  key={code}
                  type="button"
                  role="menuitemradio"
                  aria-checked={language === code}
                  className={option(language === code)}
                  onClick={() => onLanguageChange(code)}
                >
                  {t.shell.languageName[code]}
                </button>
              ))}
            </div>
          </div>
          <div className="flex flex-col gap-1 px-1">
            <span className="text-[11px] font-medium uppercase tracking-[0.04em] text-faint">{t.shell.themeLabel}</span>
            <div role="group" aria-label={t.shell.themeLabel} className="flex gap-1 rounded-lg bg-subtle p-[3px]">
              {THEMES.map((value) => {
                const Icon = THEME_ICON[value];
                return (
                  <button
                    key={value}
                    type="button"
                    role="menuitemradio"
                    aria-checked={themePreference === value}
                    aria-label={t.shell.theme[value]}
                    title={t.shell.theme[value]}
                    className={option(themePreference === value)}
                    onClick={() => onThemeChange(value)}
                  >
                    <Icon className="h-3.5 w-3.5" />
                  </button>
                );
              })}
            </div>
          </div>
          <StyleChoice t={t} option={option} />
          <div className="my-0.5 h-px bg-border" />
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              close();
              onLogout();
            }}
            className="flex items-center gap-2 rounded-md border-0 bg-transparent px-2 py-2 text-left text-[13px] font-medium text-fg hover:bg-hover"
          >
            <LogOut className="h-4 w-4 text-muted" />
            {t.shell.logout}
          </button>
        </div>
      )}
    </Popover>
  );
}

/** Interface style (Settings › Appearance has it too, with a drawing of each). */
function StyleChoice({ t, option }: { t: TranslationDictionary; option: (active: boolean) => string }) {
  const { style, choose } = useStyleChoice(t);
  return (
    <div className="flex flex-col gap-1 px-1">
      <span className="text-[11px] font-medium uppercase tracking-[0.04em] text-faint">{t.settingsV2.style}</span>
      <div role="group" aria-label={t.settingsV2.style} className="grid grid-cols-2 gap-1 rounded-lg bg-subtle p-[3px]">
        {UI_STYLES.map((value) => (
          <button key={value} type="button" role="menuitemradio" aria-checked={style === value} className={option(style === value)} onClick={() => void choose(value)}>
            {t.settingsV2.styles[value].name}
          </button>
        ))}
      </div>
    </div>
  );
}
