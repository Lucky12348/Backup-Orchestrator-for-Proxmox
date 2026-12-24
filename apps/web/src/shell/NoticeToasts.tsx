import { useEffect, useRef } from "react";

import { useBackupMode } from "../backupMode";
import type { TranslationDictionary } from "../i18n";
import { languageOf } from "../i18nDirect";
import { noticeTitle, type Notice } from "../notices";
import { useToast } from "../ui/toast";
import { directMessage } from "../views/disks/directModel";

// API codes the UI can translate (readiness reasons, disk decision, rescan).
const codeTables = (t: TranslationDictionary): Array<Record<string, string>> => [t.readiness, t.disksV2.errors, t.apiErrors];

/** B26: the notices of useAppData (former global banners) become toasts. */
export function NoticeToasts({ notices, onShown, t }: { notices: Notice[]; onShown: (id: number) => void; t: TranslationDictionary }) {
  const { toast } = useToast();
  const mode = useBackupMode();
  const shown = useRef(new Set<number>());
  useEffect(() => {
    for (const notice of notices) {
      if (shown.current.has(notice.id)) continue;
      shown.current.add(notice.id);
      toast({
        tone: notice.tone,
        title:
          mode === "direct" && notice.code && notice.code in t.direct.errors
            ? directMessage({ code: notice.code, message: notice.message, params: notice.params }, t.direct.errors, languageOf(t))
            : noticeTitle(notice, codeTables(t)),
      });
      onShown(notice.id);
    }
  }, [mode, notices, onShown, t, toast]);
  return null;
}
