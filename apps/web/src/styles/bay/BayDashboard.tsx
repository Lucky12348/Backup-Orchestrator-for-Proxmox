import { useState, type CSSProperties, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { CancelRunButton } from "../../runs/CancelRun";
import { openRunModal } from "../../runs/openRun";
import { formatDuration } from "../../runs/runModel";
import { useRunMonitor } from "../../runs/RunMonitor";
import { useRunMenu } from "../../runs/runMenu";
import { DetailsPanel, PageBar, useShellAreas } from "../../shell/areas";
import type { Language, TranslationDictionary } from "../../i18n";
import type { ExternalBackupRun } from "../../types";
import { ActionMenuArea, ActionMenuButton } from "../../ui/ActionMenu";
import { formatPercent } from "../../units";
import { ChooseDatastoreDialog } from "../../views/datastores/ChooseDatastoreDialog";
import { useDashboard, usePlannedRun, type DashboardViewProps, type TodoLine } from "../../views/dashboard/useDashboard";
import { RepairButton } from "../../views/disks/DiskBits";
import { useDisk } from "../../views/disks/DiskTag";
import { diskRows, runKind } from "../../views/disks/diskModel";
import { diskColor } from "../../views/disks/diskProfile";
import { fill, formatWhen, serverDate } from "../../views/format";
import { DashboardActions } from "./BayActions";
import { BayDisk, DiskBlock, liveFacts } from "./BayDisk";
import { BayDiskPanel, BayRunPanel, RunMachines } from "./BayDiskPanel";
import { daysSince, offsite, placeDisks, sharedPlace } from "./bayModel";
import { bayText, counted } from "./text";
import { useActiveRun, type ActiveRun } from "./useActiveRun";
import { PHONE, useMedia } from "./useMedia";

/** Dashboard of "bay": the plugged-in disks in their bay, the others on the shelf. */
export function BayDashboard(props: DashboardViewProps) {
  const { disks, runs, vms = [], language, t, alerts } = props;
  const { text: common, now, when, protection, lastSuccess, rotation, todo, lastRuns, infrastructure } = useDashboard(props);
  const text = bayText(t);
  const areas = useShellAreas();
  const active = useActiveRun(t);
  const phone = useMedia(PHONE);
  const [choosing, setChoosing] = useState(false);
  const [chosen, setChosen] = useState<number | null>(null);
  const rows = diskRows(disks, runs);
  const { bay, shelf } = placeDisks(rows);
  const placed = [...bay, ...shelf];
  const selected = placed.find((row) => row.disk.id === chosen) ?? placed.find((row) => row.disk.id === active?.run.disk_id) ?? placed[0];
  const place = sharedPlace(shelf.map((row) => row.disk.location_note));
  const machines = offsite(vms);

  const disk = (row: (typeof rows)[number], where: "bay" | "shelf") => (
    <BayDisk
      key={row.disk.id}
      row={row}
      place={where}
      active={active}
      alerts={alerts}
      runs={runs}
      selected={selected?.disk.id === row.disk.id}
      onSelect={() => {
        setChosen(row.disk.id);
        areas?.showPanel();
      }}
      location={place ? null : row.disk.location_note}
      language={language}
      t={t}
    />
  );

  const title = active
    ? active.total > 0 && (active.kind === "backup" || active.kind === "verify")
      ? counted(active.kind === "backup" ? text.copied : text.checked, active.done, { title: text.running[active.kind], total: active.total })
      : text.running[active.kind]
    : machines.total === 0
      ? text.noMachine
      : machines.covered === machines.total
        ? machines.total === 1
          ? text.offsiteOne
          : fill(text.offsiteAll, { total: machines.total })
        : counted(text.offsite, machines.covered, { total: machines.total });

  return (
    <div className="bay-dashboard" data-state={active ? "running" : "idle"}>
      <PageBar>
        <DashboardActions runs={runs} selected={selected?.disk} t={t} />
      </PageBar>

      {phone && active ? (
        <PhoneRun active={active} language={language} t={t} />
      ) : (
        <section className="bay-stage">
          <h1>{title}</h1>
          <p className="bay-lead">
            {lastSuccess ? fill(common.lastSuccess, { when: when(lastSuccess) }) : common.noSuccess}
            {protection.ignored > 0 ? (
              <>
                {", "}
                {protection.ignored === 1 ? common.ignoredOne : fill(common.ignored, { n: protection.ignored })}
                {infrastructure > 0 ? ` (${fill(common.infrastructure, { n: infrastructure })})` : null}
                {". "}
                <Link to="/assets" className="bay-link">
                  {common.reinclude}
                </Link>
              </>
            ) : null}
          </p>
          <div className="bay-row">
            <ul className="bay-bay" aria-label={text.bay} style={{ "--count": Math.max(1, bay.length) } as CSSProperties}>
              {bay.map((row) => disk(row, "bay"))}
              {bay.length === 0 ? (
                <li className="bay-slot" data-empty>
                  <span className="bay-empty">
                    <b>{text.emptyBay}</b>
                    <span>{text.emptyBayHint}</span>
                  </span>
                </li>
              ) : null}
            </ul>
            {shelf.length ? (
              <div className="bay-shelf">
                <ul aria-label={text.shelf}>{shelf.map((row) => disk(row, "shelf"))}</ul>
                <p className="bay-shelf-caption">
                  <b>{text.stored}</b>
                  {place ? <span>{place}</span> : null}
                </p>
              </div>
            ) : null}
          </div>
        </section>
      )}

      <div className="bay-columns">
        <section aria-labelledby="bay-todo">
          <h2 id="bay-todo">{common.todo}</h2>
          <ul className="bay-rows">
            {todo.map((line) => (
              <TodoRow key={line.key} line={line} t={t} onChanged={props.onChanged} onChoose={() => setChoosing(true)} />
            ))}
            {machines.without.length === 1 ? (
              <Row first={text.never} action={<Link to={`/assets?q=${encodeURIComponent((machines.without[0] as { name: string }).name)}`} className="bay-link">{text.see}</Link>} name="without_copy">
                {fill(text.without, { name: (machines.without[0] as { name: string }).name })}
              </Row>
            ) : machines.without.length > 1 ? (
              <Row first={text.never} action={<Link to="/assets" className="bay-link">{text.see}</Link>} name="without_copy">
                {fill(text.withoutMany, { n: machines.without.length })}
              </Row>
            ) : null}
            {rotation ? (
              <Row first={dayLabel(rotation.at, now, language)} action={<Link to="/planning" className="bay-link">{text.see}</Link>} name="next_rotation">
                {fill(rotation.diskPlugged ? text.planned : text.plugIn, { disk: rotation.diskLabel })}
              </Row>
            ) : null}
            {!todo.length && !machines.without.length && !rotation ? <li className="bay-note">{common.todoEmpty}</li> : null}
          </ul>
          {rotation ? null : (
            <Link to="/planning" className="bay-link">
              {common.planRotation}
            </Link>
          )}
        </section>

        <section aria-labelledby="bay-recent">
          <h2 id="bay-recent">
            <span>{text.recent}</span>
            <Link to="/activity" className="bay-link">
              {common.history}
            </Link>
          </h2>
          <ul className="bay-rows">
            {lastRuns.length ? null : <li className="bay-note">{common.noRuns}</li>}
            {lastRuns.map(({ run, tone }) => (
              <RunRow key={run.id} run={run} tone={tone} now={now} language={language} t={t} />
            ))}
          </ul>
        </section>
      </div>

      <DetailsPanel label={text.details}>
        {active && active.run.disk_id === null && chosen === null ? (
          <BayRunPanel active={active} language={language} t={t} />
        ) : selected ? (
          <BayDiskPanel key={selected.disk.id} row={selected} active={active} alerts={alerts} runs={runs} language={language} t={t} />
        ) : (
          <p className="bay-note bay-panel-empty">{text.emptyBayHint}</p>
        )}
      </DetailsPanel>
      <ChooseDatastoreDialog open={choosing} missing={props.missingDatastore ?? null} onClose={() => setChoosing(false)} onChanged={() => props.onChanged?.()} language={language} t={t} />
    </div>
  );
}

/** "Sunday" within the week, then "29 Mar": a narrow column. */
function dayLabel(at: string, now: Date, language: Language): string {
  const date = new Date(at);
  const label = new Intl.DateTimeFormat(language === "fr" ? "fr-FR" : "en-GB", daysSince(now, date) < 7 ? { weekday: "long" } : { day: "numeric", month: "short" }).format(date);
  return label.charAt(0).toUpperCase() + label.slice(1);
}

function Row({ first, children, action, name, tone }: { first: ReactNode; children: ReactNode; action: ReactNode; name: string; tone?: "err" }) {
  return (
    <li className="bay-line" data-todo={name}>
      <span className="bay-line-first">{first}</span>
      <span className="bay-line-text" data-tone={tone}>
        {children}
      </span>
      <span className="bay-line-action">{action}</span>
    </li>
  );
}

/** First column: the age PBO knows, else the disk it is about. */
function TodoRow({ line, t, onChanged, onChoose }: { line: TodoLine; t: TranslationDictionary; onChanged?: () => Promise<void> | void; onChoose: () => void }) {
  const text = bayText(t);
  const disk = useDisk({ id: line.diskId });
  const days = line.item.alert?.code === "rotation_stale" ? Number(line.item.alert.params.days) : NaN;
  const first = Number.isFinite(days) ? fill(text.days, { n: Math.round(days) }) : disk ? <span data-disk-color={diskColor(disk.color) ?? "none"} data-disk-swatch="sm" /> : "";
  const action =
    line.act === "datastore" ? (
      <button type="button" className="bay-link" onClick={onChoose}>
        {line.action}
      </button>
    ) : line.act === "repair" && line.diskId !== undefined ? (
      <RepairButton diskId={line.diskId} lost={line.lost} t={t} onChanged={onChanged} className="bay-button-small" />
    ) : line.act === "confirm" && line.item.runId ? (
      <ConfirmActions runId={line.item.runId} t={t} onChanged={onChanged} />
    ) : (
      <Link to={line.item.href} className="bay-link">
        {line.action}
      </Link>
    );
  return (
    <Row first={first} action={action} name={line.name} tone={line.item.tone === "err" ? "err" : undefined}>
      {line.label}
    </Row>
  );
}

function ConfirmActions({ runId, t, onChanged }: { runId: number; t: TranslationDictionary; onChanged?: () => Promise<void> | void }) {
  const { busy, act } = usePlannedRun(runId, t, onChanged);
  return (
    <>
      <button type="button" className="bay-link" disabled={busy} onClick={() => void act(true)}>
        {t.dashboardV2.todoConfirm}
      </button>
      <button type="button" className="bay-link" disabled={busy} onClick={() => void act(false)}>
        {t.dashboardV2.todoCancel}
      </button>
    </>
  );
}

function RunRow({ run, tone, now, language, t }: { run: ExternalBackupRun; tone: string; now: Date; language: Language; t: TranslationDictionary }) {
  const text = bayText(t);
  const actions = useRunMenu(run, t, language);
  const disk = useDisk({ id: run.disk_id })?.display_name ?? run.disk_name ?? t.restorePbs.place;
  const what = fill(text.run[runKind(run)], { disk });
  const machines = tone === "ok" && runKind(run) === "backup" && run.completed_groups ? (run.completed_groups === 1 ? text.machine : fill(text.machines, { n: run.completed_groups })) : null;
  const end = run.finished_at ? Math.round((serverDate(run.finished_at).getTime() - serverDate(run.started_at).getTime()) / 1000) : null;
  const label = fill(t.menu.label, { name: disk });
  return (
    <ActionMenuArea as="li" actions={actions} label={label} className="bay-line" tabIndex={-1} data-run={run.id}>
      <span className="bay-line-first">{formatWhen(run.started_at, language, now, { ...t.dashboardV2, today: text.today, yesterday: text.yesterday })}</span>
      <button type="button" className="bay-line-text" data-tone={tone === "err" ? "err" : undefined} onClick={() => openRunModal(run.id)}>
        {tone === "err" ? fill(text.failed, { what }) : tone === "off" ? fill(text.cancelled, { what }) : [what, machines].filter(Boolean).join(", ")}
      </button>
      <span className="bay-line-action">
        <span>{tone === "run" ? t.dashboardV2.inProgress : formatDuration(end, language)}</span>
        <ActionMenuButton actions={actions} label={label} />
      </span>
    </ActionMenuArea>
  );
}

/** Phone: the task in progress takes the whole width (baie-telephone.png). */
function PhoneRun({ active, language, t }: { active: ActiveRun; language: Language; t: TranslationDictionary }) {
  const text = bayText(t);
  const monitor = useRunMonitor();
  const disk = useDisk({ id: active.run.disk_id });
  const title = active.machine || active.kind === "repair" || active.kind === "eject" ? fill(text.phone[active.kind], { machine: active.machine ?? "", disk: active.disk }) : text.running[active.kind];
  return (
    <section className="bay-phone-run">
      <h1>{title}</h1>
      {disk ? (
        <DiskBlock disk={disk} active={active} language={language} t={t} height={290} />
      ) : (
        <p className="bay-phone-percent">
          <b>{formatPercent(active.percent, language)}</b>
          <span>{liveFacts(active, language)}</span>
        </p>
      )}
      <RunMachines active={active} language={language} t={t} />
      <div className="bay-phone-actions">
        <button type="button" className="bay-button bay-on-dark" onClick={() => monitor.openRun(active.run.id)}>
          {text.log}
        </button>
        <CancelRunButton run={active.run} t={t} onDone={monitor.refresh} className="bay-button" />
      </div>
    </section>
  );
}
