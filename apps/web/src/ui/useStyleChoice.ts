import type { TranslationDictionary } from "../i18n";
import { useUiStyle } from "../styles/StyleProvider";
import type { UiStyle } from "../styles/styleModel";
import { useAppearance } from "./AppearanceProvider";
import { useErrorToast } from "./toast";

/** Interface style: the choice of Settings, the user menu and the search. */
export function useStyleChoice(t: TranslationDictionary) {
  const { style } = useUiStyle();
  const { update } = useAppearance();
  const toastError = useErrorToast(t);
  const choose = (next: UiStyle) => (next === style ? Promise.resolve() : update({ style: next }).catch((error) => toastError(error)));
  return { style, choose };
}
