import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { useNow } from "../../ui/useNow";
import { useReconnect } from "../../useConnection";
import { ArchiveRestore, CalendarClock, ChevronDown, CircleArrowUp, HardDrive, Search, ShieldCheck, Trash2, Unplug, Wrench } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

import { getActivityFeed, type ActivityItem } from "../../api";
import { useBackupMode } from "../../backupMode";
import { cn } from "../../components/ui/utils";
import { StatusIcon, type StatusKind } from "../../ui/StatusIcon";
import { HANDOFF_CODES } from "../../handoff";
import type { Language, TranslationDictionary } from "../../i18n";
import { openRunModal } from "../../runs/openRun";
import { useConfirm } from "../../ui/confirm";
import { PageTitle } from "../../ui/PageTitle";
import { PageBar } from "../../shell/areas";
import { fill, formatWhen } from "../format";
import { DiskTag } from "../disks/DiskTag";
import { useRunMenu } from "../../runs/runMenu";
import { ActionMenuArea, ActionMenuButton } from "../../ui/ActionMenu";
import {
  ACTIVITY_STATES,
  ACTIVITY_TYPES,
  PERIODS,
  activityDisks,
  activityState,
  activitySummary,
  durationText,
  filterActivity,
  groupActivity,
  type ActivityFilters,
  type ActivityGroup,
  type ActivityTypeFilter,
  type ActivityState,
  type ActivityType,
} from "./activityModel";

const STATE_KIND: Record<ActivityState, StatusKind | null> = { ok: "success", failed: "failed", running: "running", info: null };
const TYPE_ICON: Record<ActivityType, typeof HardDrive> = { backup: HardDrive, eject: Unplug, verify: ShieldCheck, repair: Wrench, restore: ArchiveRestore, detection: HardDrive, planning: CalendarClock, update: CircleArrowUp };

/** Failure step code → its translated label (usb_device_not_found, copy_disk_full…). */
function failureTexts(t: TranslationDictionary, direct: boolean): Record<string, string> {
  const entries = HANDOFF_CODES.map((code) => [code, t.handoff[code].step]);
  return { ...Object.fromEntries(entries), ...t.updates.reasons, ...t.restore.failure, ...(direct ? t.direct.failure : t.restorePbs.failure) };
}

const select = "h-8 rounded-lg border border-solid border-border bg-subtle px-2 text-[13px] text-fg outline-none focus:border-accent";

export interface ActivityViewProps {
  language: Language;
  t: TranslationDictionary;
  refreshKey: string;
  /** Deletes the old runs (keeps the 10 latest of each kind); returns when done. */
  onCleanup: () => Promise<void> | void;
  cleaning: boolean;
  fetchFeed?: typeof getActivityFeed;
  now?: Date;
}

export function ActivityView({ language, t, refreshKey, onCleanup, cleaning, fetchFeed = getActivityFeed, now: fixedNow }: ActivityViewProps) {
  const text = t.activityV2;
  const confirm = useConfirm();
  const [items, setItems] = useState<ActivityItem[] | null>(null);
  const [failed, setFailed] = useState(false);
  // Phase 5h.1: "See all in Activity" from a disk opens the list filtered on it (?disk=<id>).
  const diskParam = Number(new URLSearchParams(useLocation().search).get("disk")) || null;
  const [filters, setFilters] = useState<ActivityFilters>({ type: "runs", state: "", diskId: diskParam, days: diskParam ? 365 : 30, query: "" });
  const now = useNow(fixedNow);
  const fetchDays = Math.max(90, filters.days);

  const load = useCallback(async () => {
    try {
      setItems(await fetchFeed(fetchDays));
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, [fetchFeed, fetchDays]);
  useEffect(() => {
    void load();
  }, [load, refreshKey]);
  useReconnect(() => void load());

  const direct = useBackupMode() === "direct";
  const stepTexts = useMemo(() => failureTexts(t, direct), [direct, t]);
  const summary = (item: ActivityItem) => activitySummary(item, text.summary, language, stepTexts);
  const shown = filterActivity(items ?? [], filters, now, summary);
  const groups = groupActivity(shown, summary);
  const disks = activityDisks(items ?? []);
  const set = (patch: Partial<ActivityFilters>) => setFilters((current) => ({ ...current, ...patch }));

  async function cleanup() {
    if (!(await confirm({ title: text.cleanupTitle, description: text.cleanupText, confirmLabel: text.cleanupConfirm, tone: "danger" }))) return;
    await onCleanup();
    await load();
  }

  return (
    <div className="flex flex-col gap-4">
      <PageBar>
        <PageTitle tip={text.info}>{text.title}</PageTitle>
        <span className="flex-1" />
        <button
          type="button"
          disabled={cleaning}
          onClick={() => void cleanup()}
          className="flex items-center gap-2 rounded-lg border border-solid border-border bg-subtle px-3.5 py-2 text-sm font-medium text-fg hover:brightness-110 disabled:opacity-60"
        >
          <Trash2 className="h-4 w-4" />
          {text.cleanup}
        </button>
      </PageBar>

      <div role="group" aria-label={text.filters} className="flex flex-wrap items-center gap-2">
        <label className="flex h-8 min-w-[220px] flex-1 items-center gap-2 rounded-lg border border-solid border-border bg-subtle px-2.5 text-faint sm:max-w-[320px]">
          <Search className="h-3.5 w-3.5" />
          <input
            aria-label={text.search}
            placeholder={text.search}
            value={filters.query}
            onChange={(event) => set({ query: event.target.value })}
            className="min-w-0 flex-1 border-0 bg-transparent text-[13px] text-fg outline-none placeholder:text-faint"
          />
        </label>
        <select aria-label={text.allTypes} className={select} value={filters.type} onChange={(event) => set({ type: event.target.value as ActivityTypeFilter })}>
          <option value="runs">{text.runsOnly}</option>
          <option value="">{text.allTypes}</option>
          {ACTIVITY_TYPES.map((type) => (
            <option key={type} value={type}>
              {text.type[type]}
            </option>
          ))}
        </select>
        <select aria-label={text.allStates} className={select} value={filters.state} onChange={(event) => set({ state: event.target.value as ActivityState | "" })}>
          <option value="">{text.allStates}</option>
          {ACTIVITY_STATES.map((state) => (
            <option key={state} value={state}>
              {text.state[state]}
            </option>
          ))}
        </select>
        <select
          aria-label={text.allDisks}
          className={select}
          value={filters.diskId ?? ""}
          onChange={(event) => set({ diskId: event.target.value ? Number(event.target.value) : null })}
        >
          <option value="">{text.allDisks}</option>
          {disks.map((disk) => (
            <option key={disk.id} value={disk.id}>
              {disk.label}
            </option>
          ))}
        </select>
        <select aria-label={text.periodLabel} className={select} value={filters.days} onChange={(event) => set({ days: Number(event.target.value) })}>
          {PERIODS.map((days) => (
            <option key={days} value={days}>
              {text.period[String(days) as keyof typeof text.period]}
            </option>
          ))}
        </select>
      </div>

      <section className="overflow-hidden pbo-card rounded-lg border border-solid border-border bg-surface">
        {failed ? <p className="m-0 px-5 py-4 text-[13px] text-danger-text">{text.loadFailed}</p> : null}
        {items === null && !failed ? <p className="m-0 px-5 py-4 text-[13px] text-faint">{text.loading}</p> : null}
        {items !== null && shown.length === 0 ? (
          <p className="m-0 px-5 py-8 text-center text-[13px] text-faint">{items.length ? text.noMatch : text.empty}</p>
        ) : null}
        <ol className="m-0 list-none p-0">
          {groups.map((group) => (
            <ActivityGroupRow key={group.item.id} group={group} summary={summary} language={language} t={t} now={now} />
          ))}
        </ol>
      </section>
    </div>
  );
}

/** One line; identical consecutive entries are one line "×N" that unfolds. */
export function ActivityGroupRow({
  group,
  summary,
  language,
  t,
  now,
}: {
  group: ActivityGroup<ActivityItem>;
  summary: (item: ActivityItem) => string;
  language: Language;
  t: TranslationDictionary;
  now: Date;
}) {
  const [open, setOpen] = useState(false);
  if (group.count === 1) return <ActivityRow item={group.item} summary={summary(group.item)} language={language} t={t} now={now} />;
  const text = t.activityV2;
  return (
    <li data-group={group.count} className="border-0 border-b border-solid border-border last:border-b-0">
      <ol className="m-0 list-none p-0">
        <ActivityRow
          item={group.item}
          summary={summary(group.item)}
          language={language}
          t={t}
          now={now}
          badge={
            <button
              type="button"
              aria-expanded={open}
              aria-label={open ? text.collapse : fill(text.expand, { n: group.count })}
              title={open ? text.collapse : fill(text.expand, { n: group.count })}
              onClick={(event) => {
                event.stopPropagation();
                setOpen(!open);
              }}
              className="inline-flex items-center gap-0.5 rounded-full border-0 bg-subtle px-2 py-px text-[11px] font-semibold text-muted hover:text-fg"
            >
              {fill(text.times, { n: group.count })}
              <ChevronDown className={cn("h-3 w-3 transition-transform", open && "rotate-180")} />
            </button>
          }
        />
        {open
          ? group.members.map((member) => (
              <ActivityRow key={`member-${member.id}`} item={member} summary={summary(member)} language={language} t={t} now={now} nested />
            ))
          : null}
      </ol>
    </li>
  );
}

export function ActivityRow({
  item,
  summary,
  language,
  t,
  now,
  badge,
  nested,
}: {
  item: ActivityItem;
  summary: string;
  language: Language;
  t: TranslationDictionary;
  now: Date;
  badge?: ReactNode;
  nested?: boolean;
}) {
  const text = t.activityV2;
  const state = activityState(item);
  const kind = STATE_KIND[state];
  const TypeIcon = TYPE_ICON[item.type];
  const duration = durationText(item.duration_seconds, language);
  const clickable = item.run_id !== null;
  const content = (
    <>
      <span className="flex h-5 w-5 flex-none items-center justify-center" data-state={state}>
        {kind ? <StatusIcon kind={kind} /> : <TypeIcon className="h-4 w-4 text-faint" />}
      </span>
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[13px]">
          <span className="inline-flex items-center gap-1 font-medium">
            <TypeIcon className="h-3.5 w-3.5 text-faint" />
            {text.type[item.type]}
          </span>
          {item.type === "update" ? null : (
            <>
              <span className="text-faint">·</span>
              <DiskTag id={item.disk_id} fallback={item.disk_label ?? t.restorePbs.place} t={t} className="text-muted" />
            </>
          )}
          {item.planned && item.type !== "planning" ? <span className="rounded bg-subtle px-1.5 text-[11px] text-faint">{text.planned}</span> : null}
          {badge}
        </span>
        <span className={cn("truncate text-sm", state === "failed" ? "text-danger-text" : "text-fg")}>{summary}</span>
      </span>
      <span className="flex flex-none flex-col items-end gap-0.5 text-xs text-faint">
        <span>{formatWhen(item.at, language, now, t.dashboardV2)}</span>
        {duration ? <span>{duration}</span> : null}
      </span>
    </>
  );
  const row = cn(
    "flex w-full items-center gap-3 border-0 border-b border-solid border-border bg-transparent px-5 py-3 text-left text-fg last:border-b-0",
    nested && "bg-subtle/40 pl-12",
  );
  return (
    <li data-activity={item.id} data-type={item.type} data-state={state}>
      {clickable ? (
        <RunActivityRow item={item} summary={summary} language={language} t={t} rowClass={row}>
          {content}
        </RunActivityRow>
      ) : item.type === "planning" || item.type === "update" ? (
        <Link to={item.type === "planning" ? "/planning" : "/settings#about"} className={cn(row, "no-underline hover:bg-subtle")}>
          {content}
        </Link>
      ) : (
        <div className={row}>{content}</div>
      )}
    </li>
  );
}

/** A run of the list: opens its follow-up; right click / ⋯ / long press / Shift+F10 for the run menu. */
function RunActivityRow({
  item,
  summary,
  language,
  t,
  rowClass,
  children,
}: {
  item: ActivityItem;
  summary: string;
  language: Language;
  t: TranslationDictionary;
  rowClass: string;
  children: ReactNode;
}) {
  const run = item.run_id !== null
    ? { id: item.run_id, disk_id: item.disk_id, status: item.status, started_at: item.at, verify_only: (item.type as string) === "verify", repair: (item.type as string) === "repair", kind: item.type, current_step: item.type === "eject" ? "ejected" : item.step }
    : undefined;
  const actions = useRunMenu(run, t, language);
  const label = fill(t.menu.label, { name: item.disk_label ?? t.restorePbs.place });
  return (
    <ActionMenuArea actions={actions} label={label} className="flex items-center pr-3 outline-none hover:bg-subtle focus-visible:bg-subtle" tabIndex={-1}>
      <button type="button" className={cn(rowClass, "min-w-0 flex-1 border-b-0")} onClick={() => item.run_id && openRunModal(item.run_id)} aria-label={`${t.activityV2.open}: ${summary}`}>
        {children}
      </button>
      <ActionMenuButton actions={actions} label={label} />
    </ActionMenuArea>
  );
}
