import { useEffect, useState } from "react";

import { getDiskContents, refreshDiskContents, type DiskContents } from "../../api";
import type { TranslationDictionary } from "../../i18n";
import type { ExternalDisk } from "../../types";
import { useErrorToast } from "../../ui/toast";

/** What a disk holds, as last read; `refresh` reads it again (only a mounted disk can be). */
export function useDiskContents(disk: ExternalDisk, t: TranslationDictionary, initial?: DiskContents) {
  const toastError = useErrorToast(t);
  const [contents, setContents] = useState<DiskContents | null>(initial ?? null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (initial) return;
    let cancelled = false;
    getDiskContents(disk.id).then(
      (result) => !cancelled && setContents(result),
      () => !cancelled && setContents(null),
    );
    return () => {
      cancelled = true;
    };
  }, [disk.id, disk.contents_cached_at, initial]);
  async function refresh() {
    setBusy(true);
    try {
      setContents(await refreshDiskContents(disk.id));
    } catch (error) {
      toastError(error, t.diskSheet.errors, { tone: "warning" });
    } finally {
      setBusy(false);
    }
  }
  const refreshable = Boolean(disk.pbs_datastore_name || (disk.connected && disk.direct_disk?.state === "mounted"));
  return { contents: contents?.disk_id === undefined || contents.disk_id === disk.id ? contents : null, busy, refresh, refreshable };
}
