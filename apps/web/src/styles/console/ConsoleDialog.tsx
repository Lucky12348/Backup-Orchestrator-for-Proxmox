import type { ReactNode } from "react";

import { Dialog, DialogContent, DialogTitle } from "../../components/ui/dialog";
import type { TranslationDictionary } from "../../i18n";
import { CloseButton } from "../../ui/CloseButton";

/** A setting or a detail opened from a page of this style. */
export function ConsoleDialog({ title, onClose, t, children }: { title: string; onClose: () => void; t: TranslationDictionary; children: ReactNode }) {
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="cs-dialog" aria-describedby={undefined}>
        <div className="cs-dialog-head">
          <DialogTitle>{title}</DialogTitle>
          <CloseButton label={t.shell.close} onClick={onClose} />
        </div>
        <div className="cs-dialog-body">{children}</div>
      </DialogContent>
    </Dialog>
  );
}
