import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

import { getUpdates } from "../../api";
import { useOnline, useReconnect } from "../../useConnection";
import { useEvents } from "../../useEvents";
import { mustReload, pollDelay, type UpdatesOverview } from "./updateModel";

interface Updates {
  overview: UpdatesOverview | null;
  /** Reads the state again (`check`: asks GitHub too). */
  refresh: (check?: boolean) => Promise<UpdatesOverview | null>;
  /** The answer of an action. */
  set: (next: UpdatesOverview) => void;
}

const UpdatesContext = createContext<Updates>({ overview: null, refresh: async () => null, set: () => undefined });

export function useUpdates(): Updates {
  return useContext(UpdatesContext);
}

/** The one place that knows about the update of PBO: Settings, the inbox and the
 *  update screen read it. It keeps the last answer while PBO is stopped, and
 *  loads the page again when another version answers. */
export function UpdateProvider({ children }: { children: ReactNode }) {
  const [overview, setOverview] = useState<UpdatesOverview | null>(null);
  const known = useRef<UpdatesOverview | null>(null);
  const online = useOnline();

  const set = useCallback((next: UpdatesOverview) => {
    if (mustReload(known.current, next)) {
      window.location.reload();
      return;
    }
    known.current = next;
    setOverview(next);
  }, []);
  const refresh = useCallback(
    async (check = false) => {
      try {
        const next = await getUpdates(check);
        set(next);
        return next;
      } catch {
        return null; // PBO does not answer: what was known stays on screen
      }
    },
    [set],
  );

  useEffect(() => void refresh(), [refresh]);
  useEvents(["app.update"], () => void refresh());
  useReconnect(() => void refresh());
  const delay = online ? pollDelay(overview) : null;
  useEffect(() => {
    if (delay === null) return undefined;
    const timer = window.setInterval(() => void refresh(), delay);
    return () => window.clearInterval(timer);
  }, [delay, refresh]);

  return <UpdatesContext.Provider value={{ overview, refresh, set }}>{children}</UpdatesContext.Provider>;
}
