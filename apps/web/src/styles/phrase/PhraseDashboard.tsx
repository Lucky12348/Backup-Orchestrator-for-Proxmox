import { useEffect, useState, type CSSProperties, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { getExternalBackupRun } from "../../api";
import type { Language, TranslationDictionary } from "../../i18n";
import { CancelRunButton } from "../../runs/CancelRun";
import { openRunModal } from "../../runs/openRun";
import { liveFacts, shortFacts } from "../../runs/runFacts";
import { formatDuration } from "../../runs/runModel";
import { useRunMonitor } from "../../runs/RunMonitor";
import { useRunMenu } from "../../runs/runMenu";
import { runTone } from "../../runs/runState";
import { useActiveRun, type ActiveRun } from "../../runs/useActiveRun";
import type { ExternalBackupRun } from "../../types";
import { ActionMenuArea, ActionMenuButton } from "../../ui/ActionMenu";
import { formatPercent } from "../../units";
import { useCommands } from "../../views/commands";
import { ChooseDatastoreDialog } from "../../views/datastores/ChooseDatastoreDialog";
import { findDiskBySerial } from "../../views/dashboard/dashboardModel";
import { TodoAction } from "../../views/dashboard/TodoAction";
import { useDashboard, type DashboardViewProps, type TodoLine } from "../../views/dashboard/useDashboard";
import { useDisk } from "../../views/disks/DiskTag";
import { runKind } from "../../views/disks/diskModel";
import { diskColor } from "../../views/disks/diskProfile";
import { useReadyDisk } from "../../views/disks/useReadyDisk";
import { useStaleDays } from "../../views/disks/useStaleDays";
import { fill, formatTime, serverDate } from "../../views/format";
import { daysSince } from "../../views/resources/matrixModel";
import { longestPiece, phrase, unbroken, type PhraseAction, type PhraseData } from "./phraseModel";
import { phraseText } from "./text";

/** Dashboard of "phrase": one sentence says the state, the colour says the same. */
export function PhraseDashboard(props: DashboardViewProps) {
  const { disks, runs, vms = [], language, t, alerts = [] } = props;
  const { text: common, now, mode, todo, lastRuns } = useDashboard(props);
  const text = phraseText(t);
  const active = useActiveRun(t);
  const ready = useReadyDisk(runs);
  const staleDays = useStaleDays();
  const [choosing, setChoosing] = useState(false);

  // Newest backups that ended; a cancelled one is not a failure.
  const ended = runs.filter((run) => runKind(run) === "backup" && ["ok", "err"].includes(runTone(run))).sort((a, b) => b.started_at.localeCompare(a.started_at));
  const success = ended.find((run) => runTone(run) === "ok");
  const verified = useVerified(mode === "direct" ? success?.id : undefined);
  const nameOf = (run: ExternalBackupRun) => disks.find((disk) => disk.id === run.disk_id)?.display_name ?? run.disk_name ?? "";
  const at = (run: ExternalBackupRun) => run.finished_at ?? run.started_at;
  const fresh = disks.find((disk) => disk.status === "new" && disk.connected);

  const data: PhraseData = {
    now,
    staleDays,
    active: active && { kind: active.kind, disk: active.disk, diskless: active.run.disk_id === null, machine: active.machine, done: active.done, total: active.total, stopping: Boolean(active.run.cancel_requested), cancellable: Boolean(active.run.cancellable || active.run.cancel_requested) },
    links: { pve: props.pveConnected, pbs: mode === "direct" ? undefined : props.pbsConnected, agent: props.agentConfigured ? props.agentStatus.status === "connected" : undefined },
    machines: vms,
    trustedDisks: disks.filter((disk) => disk.trusted).length,
    newDisk: fresh ? { id: fresh.id, name: fresh.display_name } : null,
    ready: ready ? { id: ready.id, name: ready.display_name } : null,
    alerts,
    todo: todo.map((line) => ({ label: line.label, href: line.item.href })),
    lastFailed: ended[0] && runTone(ended[0]) === "err" ? { id: ended[0].id, disk: nameOf(ended[0]), at: at(ended[0]) } : null,
    lastSuccess: success ? { id: success.id, disk: nameOf(success), at: at(success), machines: success.completed_groups, verified } : null,
  };
  const said = phrase(data, language);
  // The longest word decides how large the sentence can be on a narrow screen.
  const word = longestPiece(said.title);

  const upcoming = props.events
    .filter((event) => event.enabled)
    .flatMap((event) => (event.upcoming_disks?.length ? event.upcoming_disks : event.next_occurrence_at ? [{ disk_serial: event.next_disk_serial ?? event.disk_serial, scheduled_for: event.next_occurrence_at }] : []).map((next) => ({ ...next, key: `${event.id}-${next.scheduled_for}` })))
    .filter((next) => new Date(next.scheduled_for) >= now)
    .sort((a, b) => a.scheduled_for.localeCompare(b.scheduled_for))
    .slice(0, 3);

  return (
    <div className="ph-home" data-flat={said.tone}>
      <section className="ph-flat">
        <h1 style={{ "--word": word } as CSSProperties} data-size={said.title.length <= 34 ? "l" : said.title.length <= 58 ? "m" : "s"}>
          {unbroken(said.title)}
        </h1>
        <div className="ph-said">
          {active ? <Progress active={active} language={language} t={t} /> : null}
          {said.detail ? <p>{unbroken(said.detail)}</p> : null}
          <div className="ph-actions">
            {said.actions.map((action, index) => (
              <SaidAction key={action.key + index} action={action} first={index === 0} active={active} t={t} />
            ))}
          </div>
        </div>
      </section>

      <div className="ph-side">
        <section aria-labelledby="ph-next">
          <h2 id="ph-next">{text.next}</h2>
          <ul>
            {upcoming.map((next, index) => {
              const disk = findDiskBySerial(disks, next.disk_serial);
              const name = disk?.display_name ?? next.disk_serial;
              return (
                <Line
                  key={next.key}
                  first={index === 0 ? <b>{dayLabel(next.scheduled_for, now, language, text)}</b> : dayLabel(next.scheduled_for, now, language, text)}
                  title={fill(disk?.connected ? text.planned : text.plug, { disk: name, time: formatTime(next.scheduled_for, language) })}
                  second={disk?.connected ? null : disk?.location_note}
                  action={<Link to="/planning" className="ph-link">{text.move}</Link>}
                  name="next_rotation"
                />
              );
            })}
            {todo.map((line) => (
              <TodoRow key={line.key} line={line} t={t} onChanged={props.onChanged} onChoose={() => setChoosing(true)} />
            ))}
            {upcoming.length ? null : (
              <Line first="" title={todo.length ? text.disabledRotation : `${text.nothingNext} ${text.disabledRotation}.`} action={<Link to="/planning" className="ph-link">{common.planRotation}</Link>} name="no_rotation" />
            )}
          </ul>
        </section>
        <section aria-labelledby="ph-past">
          <h2 id="ph-past">{text.past}</h2>
          <ul>
            {lastRuns.map(({ run, tone }) => (
              <RunLine key={run.id} run={run} tone={tone} now={now} language={language} t={t} />
            ))}
            {lastRuns.length ? null : <li className="ph-none">{common.noRuns}</li>}
          </ul>
          {lastRuns.length ? (
            <Link to="/activity" className="ph-link">
              {text.allRuns}
            </Link>
          ) : null}
        </section>
      </div>
      <ChooseDatastoreDialog open={choosing} missing={props.missingDatastore ?? null} onClose={() => setChoosing(false)} onChanged={() => props.onChanged?.()} language={language} t={t} />
    </div>
  );
}

/** True only when every machine of this backup was read back without an error. */
function useVerified(runId: number | undefined): boolean {
  const [result, setResult] = useState<{ id: number; ok: boolean } | null>(null);
  useEffect(() => {
    if (runId === undefined) return undefined;
    let cancelled = false;
    getExternalBackupRun(runId).then(
      ({ machines }) => {
        const done = (machines ?? []).filter((machine) => machine.status === "done");
        if (!cancelled) setResult({ id: runId, ok: done.length > 0 && done.every((machine) => machine.verify_result === "ok") });
      },
      () => undefined, // not known: not said
    );
    return () => {
      cancelled = true;
    };
  }, [runId]);
  return result !== null && result.id === runId && result.ok;
}

function SaidAction({ action, first, active, t }: { action: PhraseAction; first: boolean; active: ActiveRun | null; t: TranslationDictionary }) {
  const commands = useCommands();
  const monitor = useRunMonitor();
  const disk = useDisk({ id: action.key === "backup" ? action.id : null });
  const className = first ? "ph-button ph-first" : "ph-button";
  if (action.key === "cancel") return active ? <CancelRunButton run={active.run} t={t} onDone={monitor.refresh} className="ph-button" /> : null;
  if (action.key === "link") {
    return (
      <Link to={action.href} className={className}>
        <span>{action.label}</span>
      </Link>
    );
  }
  const act = () => {
    if (action.key === "log" && active) monitor.openRun(active.run.id);
    if (action.key === "run") openRunModal(action.id);
    if (action.key === "restore") commands.restore({});
    if (action.key === "backup" && disk) commands.backup(disk);
  };
  return (
    <button type="button" className={className} onClick={act} data-said={action.key}>
      <span>{action.label}</span>
    </button>
  );
}

/** What is measured, and the machines one by one (phrase-telephone). */
function Progress({ active, language, t }: { active: ActiveRun; language: Language; t: TranslationDictionary }) {
  const text = phraseText(t);
  const facts = liveFacts(active, language);
  const label = formatPercent(active.percent, language);
  return (
    <div className="ph-progress" data-run={active.run.id}>
      <div role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={active.percent} aria-valuetext={label} aria-label={active.disk} className="ph-bar">
        <span style={{ width: `${active.percent}%` }} />
      </div>
      <p className="ph-bar-facts">
        <b>{label}</b>
        <span>{unbroken([active.machine, facts].filter(Boolean).join(", "))}</span>
      </p>
      {active.rows.length + active.pending > 0 ? (
        <ul>
          {active.rows.map((row) => (
            <li key={row.group} data-resource={row.state}>
              <span>{unbroken(active.machineOf(row))}</span>
              <span>{shortFacts(row, t, language)}</span>
            </li>
          ))}
          {active.pending ? <li data-resource="pending">{active.pending === 1 ? text.waiting.one : fill(text.waiting.many, { n: active.pending })}</li> : null}
        </ul>
      ) : null}
    </div>
  );
}

function dayLabel(iso: string, now: Date, language: Language, text: { today: string; yesterday: string }): string {
  const date = serverDate(iso);
  const ahead = date > now;
  const days = ahead ? daysSince(now, date) : daysSince(date, now);
  if (days === 0) return text.today;
  if (days === 1 && !ahead) return text.yesterday;
  const label = new Intl.DateTimeFormat(language === "fr" ? "fr-FR" : "en-GB", ahead && days < 7 ? { weekday: "long" } : { day: "numeric", month: "short" }).format(date);
  return label.charAt(0).toUpperCase() + label.slice(1);
}

function Line({ first, title, second, action, name, tone }: { first: ReactNode; title: string; second?: string | null; action: ReactNode; name: string; tone?: "err" }) {
  return (
    <li className="ph-line" data-todo={name}>
      <span className="ph-when">{first}</span>
      <span className="ph-what">
        <b data-tone={tone}>{unbroken(title)}</b>
        {second ? <span>{unbroken(second)}</span> : null}
      </span>
      <span className="ph-line-action">{action}</span>
    </li>
  );
}

function TodoRow({ line, t, onChanged, onChoose }: { line: TodoLine; t: TranslationDictionary; onChanged?: () => Promise<void> | void; onChoose: () => void }) {
  const text = phraseText(t);
  const disk = useDisk({ id: line.diskId });
  return (
    <Line
      first={line.item.alert?.code === "rotation_stale" ? text.late : text.todo}
      title={line.label}
      second={disk?.location_note}
      action={<TodoAction line={line} t={t} onChanged={onChanged} onChoose={onChoose} linkClass="ph-link" />}
      name={line.name}
      tone={line.item.tone === "err" ? "err" : undefined}
    />
  );
}

function RunLine({ run, tone, now, language, t }: { run: ExternalBackupRun; tone: string; now: Date; language: Language; t: TranslationDictionary }) {
  const text = phraseText(t);
  const actions = useRunMenu(run, t, language);
  const disk = useDisk({ id: run.disk_id });
  const name = disk?.display_name ?? run.disk_name ?? t.restorePbs.place;
  const what = fill(text.run[runKind(run)], { disk: name });
  const machines = tone === "ok" && runKind(run) === "backup" && run.completed_groups ? (run.completed_groups === 1 ? text.machine : fill(text.machines, { n: run.completed_groups })) : null;
  const seconds = run.finished_at ? Math.round((serverDate(run.finished_at).getTime() - serverDate(run.started_at).getTime()) / 1000) : null;
  const label = fill(t.menu.label, { name });
  return (
    <ActionMenuArea as="li" actions={actions} label={label} className="ph-line" tabIndex={-1} data-run={run.id}>
      <span className="ph-when">{dayLabel(run.started_at, now, language, text)}</span>
      <span className="ph-what">
        <b data-tone={tone === "err" ? "err" : undefined}>
          {disk ? <span data-disk-color={diskColor(disk.color) ?? "none"} data-disk-swatch="dot" /> : null}
          {unbroken(tone === "err" ? fill(text.failed, { what }) : tone === "off" ? fill(text.cancelled, { what }) : what)}
        </b>
        <span>{tone === "run" ? t.dashboardV2.inProgress : [machines, formatDuration(seconds, language)].filter(Boolean).join(", ")}</span>
      </span>
      <span className="ph-line-action">
        <button type="button" className="ph-link" aria-label={`${text.open}, ${what}`} onClick={() => openRunModal(run.id)}>
          {text.open}
        </button>
        <ActionMenuButton actions={actions} label={label} />
      </span>
    </ActionMenuArea>
  );
}
