import { useEffect } from "react";

import type { TranslationDictionary } from "../i18n";
import { useToast } from "../ui/toast";
import { useOnline } from "../useConnection";
import { updateScreen } from "../views/updates/updateModel";
import { useUpdates } from "../views/updates/UpdateProvider";

const TOAST_ID = "connection";

/** B60: one toast while PBO does not answer, closed when it does. */
export function ConnectionToast({ t }: { t: TranslationDictionary }) {
  const { toast, dismiss } = useToast();
  const online = useOnline();
  const title = t.apiErrors.network;
  // During an update PBO is stopped on purpose: its own screen says so.
  const { overview } = useUpdates();
  const updating = updateScreen(overview)?.kind === "progress";
  useEffect(() => {
    if (online || updating) return undefined;
    toast({ id: TOAST_ID, tone: "warning", title, duration: 0, inbox: false });
    return () => dismiss(TOAST_ID);
  }, [online, updating, title, toast, dismiss]);
  return null;
}
