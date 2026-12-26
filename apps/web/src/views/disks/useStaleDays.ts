import { useEffect, useState } from "react";

import { getRotationStaleDays } from "../../api";

/** Settings › Backups: from how many days a disk is late (ROTATION_STALE_DAYS). */
export function useStaleDays(): number {
  const [days, setDays] = useState(30);
  useEffect(() => {
    let cancelled = false;
    getRotationStaleDays().then(
      (value) => !cancelled && setDays(value),
      () => undefined, // the default of the server
    );
    return () => {
      cancelled = true;
    };
  }, []);
  return days;
}
