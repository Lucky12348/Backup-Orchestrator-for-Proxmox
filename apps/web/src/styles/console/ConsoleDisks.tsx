import { useState } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { rescanDisks } from "../../api";
import { focusedDiskId } from "../../liveDisks";
import { useErrorToast, useToast } from "../../ui/toast";
import { diskRows, inTab } from "../../views/disks/diskModel";
import type { DisksViewProps } from "../../views/disks/DisksView";
import { DiskTable, OtherDiskTable } from "./DiskTable";
import { consoleText } from "./text";

/** /disks — the backup disks, the ones waiting for a decision, the ones set aside. */
export function ConsoleDisks({ disks, runs, language, t }: DisksViewProps) {
  const text = consoleText(t);
  const { toast } = useToast();
  const toastError = useErrorToast(t);
  const focus = focusedDiskId(useLocation().search);
  const [searching, setSearching] = useState(false);
  if (focus) return <Navigate to={`/disks/${focus}`} replace />;

  const rows = diskRows(disks, runs);
  const fresh = rows.filter((row) => row.status === "new");
  const backup = rows.filter((row) => row.disk.trusted && !["new", "rejected", "ignored", "hidden"].includes(row.status));
  const other = rows.filter((row) => !fresh.includes(row) && !backup.includes(row));
  const hidden = other.filter((row) => inTab(row.status, row.disk, "hidden"));
  const aside = other.filter((row) => !hidden.includes(row));

  async function search() {
    setSearching(true);
    try {
      await rescanDisks();
      toast({ tone: "success", title: t.disksV2.rescanDone });
    } catch (error) {
      toastError(error, t.disksV2.errors);
    } finally {
      setSearching(false);
    }
  }
  return (
    <div className="cs-page" data-disks-page>
      <h1>{text.disks.title}</h1>
      <div className="cs-actions cs-page-actions">
        <button type="button" className="cs-button" disabled={searching} onClick={() => void search()} data-rescan>{searching ? text.disks.searching : text.disks.search}</button>
      </div>
      {fresh.length ? (
        <section>
          <h2>{text.disks.review}</h2>
          <p className="cs-note">{text.disks.reviewText}</p>
          <OtherDiskTable rows={fresh} label={text.disks.review} t={t} language={language} />
        </section>
      ) : null}
      {backup.length ? <DiskTable disks={backup.map((row) => row.disk)} t={t} language={language} /> : fresh.length ? null : <p className="cs-empty"><b>{text.disks.empty}</b> {text.disks.emptyText}</p>}
      {aside.length ? (
        <section>
          <h2>{text.disks.other}</h2>
          <OtherDiskTable rows={aside} label={text.disks.other} t={t} language={language} />
        </section>
      ) : null}
      {hidden.length ? (
        <details className="cs-details">
          <summary>{t.disksV2.tabs.hidden} ({hidden.length})</summary>
          <OtherDiskTable rows={hidden} label={t.disksV2.tabs.hidden} t={t} language={language} />
        </details>
      ) : null}
    </div>
  );
}
