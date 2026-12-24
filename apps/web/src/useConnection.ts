import { useEffect, useRef, useSyncExternalStore } from "react";

import { isOnline, onConnectionChange } from "./connection";

export function useOnline(): boolean {
  return useSyncExternalStore(onConnectionChange, isOnline, () => true);
}

/** Runs `reload` once each time PBO answers again (B60). */
export function useReconnect(reload: () => void): void {
  const latest = useRef(reload);
  latest.current = reload;
  useEffect(() => onConnectionChange(() => { if (isOnline()) latest.current(); }), []);
}
