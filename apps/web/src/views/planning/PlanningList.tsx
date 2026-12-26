import { Fragment } from "react";

import type { TranslationDictionary } from "../../i18n";
import type { ScheduledBackupEvent } from "../../types";
import { ActionMenuArea, ActionMenuButton, type MenuAction } from "../../ui/ActionMenu";
import { StatusDot } from "../../ui/StatusDot";
import { DiskTag } from "../disks/DiskTag";
import { fill } from "../format";
import { momentLabel, rotationFromNext, sortPlannings, type Lang } from "./calendarModel";

export interface PlanningListProps {
  events: readonly ScheduledBackupEvent[];
  tz: string;
  lang: Lang;
  t: TranslationDictionary;
  menuFor: (event: ScheduledBackupEvent) => MenuAction[];
  onEdit: (event: ScheduledBackupEvent) => void;
  onCreate: () => void;
}

/** "My plannings" (Phase 8.1): every planning, inactive ones included — the
 * calendar only shows those with an occurrence in the period. */
export function PlanningList({ events, tz, lang, t, menuFor, onEdit, onCreate }: PlanningListProps) {
  const text = t.planningV2.list;
  return (
    <section aria-label={text.title} className="flex flex-col gap-1" data-planning-list>
      <h2 className="m-0 px-1 pb-1 text-[13px] font-semibold">{text.title}</h2>
      {events.length === 0 ? (
        <div className="flex flex-col items-start gap-2 rounded-xl border border-dashed border-border-strong p-3.5 text-[13px] text-muted">
          <span>{text.empty}</span>
          <button type="button" onClick={onCreate} className="border-0 bg-transparent p-0 text-left text-[13px] font-medium text-accent-text hover:underline">
            {text.createFirst}
          </button>
        </div>
      ) : (
        <ul className="m-0 flex max-h-[420px] list-none flex-col gap-0.5 overflow-y-auto p-0">
          {sortPlannings(events).map((event) => {
            const actions = menuFor(event);
            const label = fill(t.menu.label, { name: event.title });
            const running = event.active_run?.status === "running";
            return (
              // The button inside takes the focus (and Shift+F10), not the row.
              <ActionMenuArea key={event.id} as="li" actions={actions} label={label} tabIndex={-1} className="flex items-start rounded-lg outline-none hover:bg-hover">
                <button
                  type="button"
                  onClick={() => onEdit(event)}
                  title={event.title}
                  className="flex min-w-0 flex-1 flex-col gap-1 rounded-lg border-0 bg-transparent px-2 py-2 text-left text-fg"
                  data-planning={event.id}
                >
                  <span className="w-full truncate text-[13px] font-medium">{event.title}</span>
                  <span className="flex flex-wrap items-center gap-x-2 text-xs text-muted">
                    <StatusDot tone={running ? "run" : event.enabled ? "ok" : "off"} className="text-xs">
                      {running ? t.planningV2.status.running : event.enabled ? text.active : text.inactive}
                    </StatusDot>
                    {event.enabled ? <span>{event.next_occurrence_at ? momentLabel(event.next_occurrence_at, tz, lang) : text.noDate}</span> : null}
                  </span>
                  <span className="flex w-full min-w-0 flex-wrap gap-x-2.5 gap-y-1 text-xs text-muted">
                    {rotationFromNext(event).map((serial, index) => (
                      <Fragment key={serial}>
                        {index === 1 ? <span>{text.then}</span> : null}
                        <DiskTag serial={serial} fallback={serial === event.disk_serial ? event.disk_label_or_model : null} t={t} className="max-w-full" />
                      </Fragment>
                    ))}
                  </span>
                </button>
                <ActionMenuButton actions={actions} label={label} className="mr-0.5 mt-1" />
              </ActionMenuArea>
            );
          })}
        </ul>
      )}
    </section>
  );
}
