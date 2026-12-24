import { useEffect } from "react";

import type { TranslationDictionary } from "../i18n";
import { useToast } from "../ui/toast";
import { useOnline } from "../useConnection";

const TOAST_ID = "connection";

/** B60: one toast while PBO does not answer, closed when it does. */
export function ConnectionToast({ t }: { t: TranslationDictionary }) {
  const { toast, dismiss } = useToast();
  const online = useOnline();
  const title = t.apiErrors.network;
  useEffect(() => {
    if (online) return undefined;
    toast({ id: TOAST_ID, tone: "warning", title, duration: 0, inbox: false });
    return () => dismiss(TOAST_ID);
  }, [online, title, toast, dismiss]);
  return null;
}
