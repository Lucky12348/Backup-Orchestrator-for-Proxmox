import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { getExternalBackupRun } from "../../api";
import { CancelRunButton, canCancel, cancelKind, isStopping, useCancelRun } from "../../runs/CancelRun";
import { rowFacts } from "../../runs/LiveRunModal";
import {
  copiedCount,
  copySummary,
  excludedVolumes,
  formatBytes,
  formatDuration,
  isDamaged,
  isEjectRun,
  isRunning,
  resourceRows,
  runPercent,
  runStats,
  runSteps,
  stepStates,
  stepTimings,
  type JournalEntry,
  type ResourceRow,
  type RunLike,
  type RunStepKey,
  type StepState,
} from "../../runs/runModel";
import { useRunMonitor } from "../../runs/RunMonitor";
import { isCancelledRun } from "../../runs/runState";
import { runTitle } from "../../runs/runTitle";
import { PHONE, useMedia } from "../../ui/useMedia";
import { wholePercent } from "../../units";
import { useCommands } from "../../views/commands";
import { RepairButton } from "../../views/disks/DiskBits";
import { ExcludedList } from "../../views/disks/ExcludedList";
import { fill, formatTime } from "../../views/format";
import { RestoreReport } from "../../views/restore/RestoreReport";
import type { PageProps } from "../types";
import { useConsole } from "./ConsoleData";
import { groupOf, type Mark } from "./consoleModel";
import { DataTable, type Column } from "./DataTable";
import { capital, whenAt } from "./dates";
import { Bar } from "./facts";
import { MarkIcon } from "./icons";
import { RunLog } from "./RunLog";
import { consoleText, type ConsoleText } from "./text";

/** /runs/:id — a backup, a check, a repair, a restore or an eject, running or over. */
export function ConsoleRun({ t, language }: PageProps) {
  const id = Number(useParams().id);
  const { followRun, activeRun } = useRunMonitor();
  const text = consoleText(t).run;
  const [missing, setMissing] = useState(false);
  useEffect(() => {
    let left = false;
    setMissing(false);
    followRun(id);
    getExternalBackupRun(id).catch((error: { status?: number }) => !left && setMissing(error?.status === 404 || error?.status === 422));
    return () => {
      left = true;
      followRun(null);
    };
  }, [id, followRun]);
  if (activeRun?.id === id) return <Task run={activeRun} t={t} language={language} />;
  return (
    <div className="cs-page" data-run-page={id}>
      <p className="cs-crumb"><Link to="/activity">{consoleText(t).tasks.label}</Link></p>
      {missing ? <p className="cs-empty"><b>{text.notFound}</b> {text.notFoundText}</p> : <p className="cs-empty" role="status">{consoleText(t).loading}</p>}
    </div>
  );
}

const ROW_MARK: Record<ResourceRow["state"], Mark> = { done: "ok", running: "run", failed: "err", pending: "wait", skipped: "off" };
const STEP_MARK: Record<StepState, Mark> = { done: "ok", active: "run", upcoming: "wait", failed: "err", skipped: "off", not_run: "off" };

function Task({ run, t, language }: { run: RunLike; t: PageProps["t"]; language: PageProps["language"] }) {
  const all = consoleText(t);
  const text = all.run;
  const { disks, mode, now: minute, vms } = useConsole();
  const monitor = useRunMonitor();
  const commands = useCommands();
  const phone = useMedia(PHONE);
  const { confirmAndCancel } = useCancelRun(t, monitor.refresh);
  const running = isRunning(run);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [running]);

  const entries = (monitor.journal?.entries ?? []) as JournalEntry[];
  const disk = disks.find((item) => item.id === run.disk_id);
  const diskName = run.disk_id === null ? null : (monitor.diskName(run.disk_id) ?? run.disk_name ?? `#${run.disk_id}`);
  const eject = isEjectRun(run, entries);
  const cancelled = isCancelledRun(run);
  const steps = runSteps(run);
  const states = stepStates(run, entries);
  const timings = stepTimings(run, entries, steps, states, now);
  const stats = runStats(run, now);
  const { rows, pending } = resourceRows(run, entries);
  const percent = Math.floor(runPercent(run, entries));
  const mark: Mark = running ? "run" : run.status === "success" ? "ok" : cancelled ? "off" : "err";
  const duration = formatDuration(stats.elapsedSeconds, language) ?? "";

  const copied = copiedCount(run);
  const total = run.total_groups ?? 0;
  const done = copied ?? (total ? { done: Math.min(run.completed_groups ?? 0, total), total } : null);
  const summary = !running && !copied && monitor.journal?.summary ? copySummary(monitor.journal.summary, t.runModal, language) : null;
  const sentences = [
    eject || run.kind === "restore" ? null : summary ? `${summary}.` : done ? fill((run.verify_only ? text.read : text.copied)[done.done < 2 ? "one" : "many"], done) : null,
    running ? fill(text.startedAgo, { time: formatTime(run.started_at, language), ago: duration }) : fill(text.ended, { start: whenAt(run.started_at, language, minute, all), duration }),
  ].filter(Boolean);
  const active = steps[states.indexOf("active")];
  const title = runTitle(run, entries, t);
  const onDisk = running && !eject && run.kind !== "restore";

  return (
    <div className="cs-page" data-run-page={run.id}>
      <p className="cs-crumb"><Link to="/activity">{all.tasks.label}</Link></p>
      <h1>
        <MarkIcon mark={mark} />
        {onDisk && diskName ? <span>{fill(text.on, { title, disk: diskName })}</span> : <><span>{title}</span> {diskName ? <small>{diskName}</small> : null}</>}
      </h1>
      <p role="status">
        {sentences.join(" ")} {running && diskName && !eject ? <b>{fill(text.keepPlugged, { disk: diskName })}</b> : null}
      </p>
      {running ? <Bar percent={percent} level="run" label={wholePercent(percent, language)} /> : null}
      <div className="cs-actions cs-page-actions">
        {canCancel(run) ? (
          <>
            <button type="button" className="cs-button" onClick={() => void confirmAndCancel(run)} data-run-cancel={run.id}>{text.stop[cancelKind(run)]}</button>
            {run.verify_only || run.kind === "restore" ? null : <p>{text.stopKeeps}</p>}
          </>
        ) : isStopping(run) ? (
          <CancelRunButton run={run} t={t} className="cs-button" />
        ) : null}
        {mode === "pbs" && run.status === "failed" && (run.current_step === "verify_failed" || run.current_step === "disk_pulled") && run.disk_id !== null ? <RepairButton diskId={run.disk_id} t={t} /> : null}
        {run.status === "failed" && disk?.connected && (run.kind ?? "backup") === "backup" && !run.verify_only && !run.repair ? <button type="button" className="cs-button" onClick={() => commands.backup(disk)}>{text.retry}</button> : null}
      </div>

      {run.restoration ? (
        <div className="cs-restore"><RestoreReport item={run.restoration} diskId={run.disk_id} running={running} onAgain={() => undefined} language={language} t={t} /></div>
      ) : rows.length ? (
        <section>
          <h2>{text.machines}</h2>
          <DataTable
            label={text.machines}
            name="resource"
            rows={rows}
            rowKey={(row) => (row.machine ? `${row.group}@${row.machine.started_at}` : row.group)}
            tone={(row) => (row.state === "failed" ? "err" : row.state === "running" ? "current" : undefined)}
            columns={machineColumns({ running, t, text, language, now, minute, all, names: (group) => monitor.groupName(group), known: (group) => vms.some((vm) => groupOf(vm) === group), repeated: rows.some((row, index) => rows.findIndex((other) => other.group === row.group) !== index) })}
          />
          {pending > 0 ? <p className="cs-note">{fill(pending === 1 ? text.waiting.one : text.waiting.many, { n: pending })}</p> : null}
          {running ? null : <ExcludedList items={excludedVolumes(run.machines)} t={t} />}
        </section>
      ) : running && active === "sync" ? (
        <p className="cs-empty">{text.noMachine}</p>
      ) : null}

      <section hidden={running && !states.includes("upcoming")}>
        <h2>{running ? text.then : text.done}</h2>
        <ol className="cs-steps">
          {steps.map((step, index) =>
            running && states[index] !== "upcoming" ? null : (
              <li key={step} data-step={step} data-state={states[index]}>
                <MarkIcon mark={STEP_MARK[states[index]]} />
                <span>{stepText(step, text, diskName, disk?.effective_retention?.keep_last)}</span>
                <span className="cs-muted">{stepNote(states[index], timings[index], text, language)}</span>
              </li>
            ),
          )}
        </ol>
      </section>

      {phone ? <section><h2>{running ? all.tasks.live : all.tasks.log}</h2><RunLog t={t} language={language} /></section> : null}
      <details className="cs-details">
        <summary>{text.details}</summary>
        <dl>
          <div><dt>{text.number}</dt><dd>{run.id}</dd></div>
          {run.target_datastore ? <div><dt>{text.route}</dt><dd>{[run.source_datastore, run.target_datastore].filter(Boolean).join(" → ")}</dd></div> : null}
        </dl>
      </details>
    </div>
  );
}

function stepText(step: RunStepKey, text: ConsoleText["run"], disk: string | null, kept: number | null | undefined): string {
  if (step === "cleanup" && kept) return fill(text.steps.cleanupKept, { n: kept });
  return fill(text.steps[step], { disk: disk ?? "" });
}

function stepNote(state: StepState, seconds: number | null | undefined, text: ConsoleText["run"], language: PageProps["language"]): string {
  if (state === "skipped") return text.stepSkipped;
  if (state === "failed") return text.stepFailed;
  if (state === "not_run") return text.stepNotRun;
  return state === "upcoming" ? "" : (formatDuration(seconds ?? null, language) ?? "");
}

function machineColumns({ running, t, text, language, now, minute, all, names, known, repeated }: { running: boolean; t: PageProps["t"]; text: ConsoleText["run"]; language: PageProps["language"]; now: number; minute: Date; all: ConsoleText; names: (group: string) => string | undefined; known: (group: string) => boolean; repeated: boolean }): Column<ResourceRow>[] {
  const state = (row: ResourceRow): string => {
    const machine = row.machine;
    if (row.state === "running") return machine?.status === "done" ? text.states.reading : text.states.running;
    if (row.state === "done") return machine?.verify_result === "ok" ? text.states.read : row.noChanges ? text.states.unchanged : text.states.done;
    if (row.state === "failed" && machine) {
      if (isDamaged(machine) && machine.verify_result) return capital(t.direct.verify.result[machine.verify_result]);
      const why = machine.code ? ((t.direct.machine as Record<string, string>)[machine.code] ?? machine.reason) : machine.reason;
      return why ? `${text.states.failed}: ${why}` : text.states.failed;
    }
    return text.states[row.state];
  };
  const name = (row: ResourceRow) => names(row.group) ?? row.machine?.name ?? row.group;
  return [
    { key: "mark", label: text.state, quiet: true, phone: "icon", cell: (row) => <MarkIcon mark={ROW_MARK[row.state]} /> },
    { key: "id", label: all.machines.id, cell: (row) => row.id },
    { key: "name", label: all.machines.name, phone: "title", cell: (row) => known(row.group) ? (<Link className="cs-name" to={`/machines/${row.id}`}>{name(row)}</Link>) : name(row) },
    // A check reads several versions of the same machine: their date tells them apart.
    ...(repeated ? [{ key: "date", label: all.machine.date, phone: "detail" as const, cell: (row: ResourceRow) => (row.machine?.started_at ? capital(whenAt(row.machine.started_at, language, minute, all)) : null) }] : []),
    { key: "state", label: text.state, phone: "detail", cell: (row) => <span data-result={row.state === "failed" ? "err" : row.state === "pending" ? "off" : undefined}>{state(row)}</span> },
    ...(!running ? [] : [{
      key: "progress",
      label: text.progress,
      phone: "detail" as const,
      phoneCell: (row: ResourceRow) => (row.state === "running" ? rowFacts(row, t, language, now) : null),
      cell: (row: ResourceRow) => {
        if (row.state !== "running") return null;
        const percent = row.machine?.percent ?? null;
        return (
          <span className="cs-space-bar">
            {percent === null ? null : <Bar percent={percent} level="run" label={wholePercent(Math.floor(percent), language)} />}
            <span>{rowFacts(row, t, language, now)}</span>
          </span>
        );
      },
    }]),
    { key: "size", label: text.size, align: "right", cell: (row) => (row.state === "done" ? formatBytes(row.machine?.size_bytes ?? row.bytes, language) : null) },
  ];
}
