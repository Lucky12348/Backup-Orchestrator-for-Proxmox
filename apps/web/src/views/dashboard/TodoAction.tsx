import { Link } from "react-router-dom";

import type { TranslationDictionary } from "../../i18n";
import { RepairButton } from "../disks/DiskBits";
import { usePlannedRun, type TodoLine } from "./useDashboard";

/** What a line of "To do" offers: choose a datastore, repair, confirm or cancel, open. */
export function TodoAction({ line, t, onChanged, onChoose, linkClass, repairClass }: { line: TodoLine; t: TranslationDictionary; onChanged?: () => Promise<void> | void; onChoose: () => void; linkClass: string; repairClass?: string }) {
  if (line.act === "datastore") {
    return (
      <button type="button" className={linkClass} onClick={onChoose}>
        {line.action}
      </button>
    );
  }
  if (line.act === "repair" && line.diskId !== undefined) return <RepairButton diskId={line.diskId} lost={line.lost} t={t} onChanged={onChanged} className={repairClass} />;
  if (line.act === "confirm" && line.item.runId) return <ConfirmActions runId={line.item.runId} t={t} onChanged={onChanged} linkClass={linkClass} />;
  return (
    <Link to={line.item.href} className={linkClass}>
      {line.action}
    </Link>
  );
}

function ConfirmActions({ runId, t, onChanged, linkClass }: { runId: number; t: TranslationDictionary; onChanged?: () => Promise<void> | void; linkClass: string }) {
  const { busy, act } = usePlannedRun(runId, t, onChanged);
  return (
    <>
      <button type="button" className={linkClass} disabled={busy} onClick={() => void act(true)}>
        {t.dashboardV2.todoConfirm}
      </button>
      <button type="button" className={linkClass} disabled={busy} onClick={() => void act(false)}>
        {t.dashboardV2.todoCancel}
      </button>
    </>
  );
}
