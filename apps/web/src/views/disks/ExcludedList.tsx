import { AlertTriangle } from "lucide-react";

import { cn } from "../../components/ui/utils";
import type { TranslationDictionary } from "../../i18n";
import type { ExcludedVolume } from "../../types";
import { fill } from "../format";

/** Direct mode (Phase 8.4): what Proxmox leaves out, per machine. A warning, not an error. */
export function ExcludedList({
  items,
  names,
  t,
  className,
}: {
  items: { group: string; excluded: ExcludedVolume }[];
  names?: readonly { group: string; name: string | null }[];
  t: TranslationDictionary;
  className?: string;
}) {
  if (!items.length) return null;
  const text = t.direct.excluded;
  const groups = [...new Set(items.map((item) => item.group))];
  return (
    <div className={cn("flex gap-2 rounded-md bg-warning/15 p-3 text-[13px] leading-[1.45] text-warning-text", className)} data-excluded={items.length}>
      <AlertTriangle className="mt-0.5 h-4 w-4 flex-none" />
      <span className="flex min-w-0 flex-col gap-1">
        <b>{text.title}</b>
        {groups.map((group) => {
          const name = names?.find((machine) => machine.group === group)?.name;
          return (
            <span key={group} className="flex flex-col [overflow-wrap:anywhere]">
              <span className="font-medium">{name ? `${name} (${group})` : group}</span>
              {items
                .filter((item) => item.group === group)
                .map(({ excluded }) => (
                  <span key={excluded.volume}>{fill(text[excluded.reason], { volume: excluded.volume, path: excluded.path })}</span>
                ))}
            </span>
          );
        })}
      </span>
    </div>
  );
}
