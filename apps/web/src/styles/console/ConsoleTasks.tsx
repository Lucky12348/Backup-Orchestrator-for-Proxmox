import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { Link, useLocation } from "react-router-dom";

import type { Language, TranslationDictionary } from "../../i18n";
import { isRunning } from "../../runs/runModel";
import { useRunMonitor } from "../../runs/RunMonitor";
import type { ExternalBackupRun } from "../../types";
import { useRunMenu } from "../../runs/runMenu";
import { fill } from "../../views/format";
import { DataTable, type Column } from "./DataTable";
import { useConsole } from "./ConsoleData";
import { TASKS, tasksHeight } from "./consoleModel";
import { stamp } from "./dates";
import { MarkIcon } from "./icons";
import { RunLog } from "./RunLog";
import { store, stored } from "./stored";
import { taskDisk, taskDuration, taskMark, taskName, taskResult } from "./taskText";
import { consoleText } from "./text";

const HEIGHT_KEY = "pbo:console-tasks";
const FOLDED_KEY = "pbo:console-tasks-folded";
const SHOWN = 20;

/** The tasks of a list, as the panel, the page of a disk and that of a machine show them. */
export function TaskTable({ runs, t, language, disk = true }: { runs: readonly ExternalBackupRun[]; t: TranslationDictionary; language: Language; disk?: boolean }) {
  const text = consoleText(t);
  const { now } = useConsole();
  const monitor = useRunMonitor();
  const columns: Column<ExternalBackupRun>[] = [
    { key: "mark", label: text.tasks.result, quiet: true, phone: "icon", cell: (run) => <MarkIcon mark={taskMark(run)} /> },
    { key: "start", label: text.tasks.start, phone: "detail", cell: (run) => stamp(run.started_at, language, now, text) },
    { key: "task", label: text.tasks.task, phone: "title", cell: (run) => <Link className="cs-name" to={`/runs/${run.id}`}>{taskName(run, text)}</Link> },
    ...(disk ? [{ key: "disk", label: text.tasks.disk, phone: "detail" as const, cell: (run: ExternalBackupRun) => taskDisk(run, monitor.diskName, t) }] : []),
    { key: "duration", label: text.tasks.duration, cell: (run) => taskDuration(run, language, now) },
    { key: "result", label: text.tasks.result, phone: "detail", cell: (run) => <span data-result={taskMark(run)}>{taskResult(run, text, language)}</span> },
  ];
  return <DataTable label={text.tasks.label} columns={columns} rows={runs} rowKey={(run) => run.id} name="run" useMenu={(run) => ({ actions: useRunMenu(run, t, language), label: fill(t.menu.label, { name: `#${run.id}` }) })} />;
}

/** At the bottom of the window: the latest tasks, and the log while one is running. */
export function ConsoleTasks({ t, language }: { t: TranslationDictionary; language: Language }) {
  const text = consoleText(t);
  const { status } = useConsole();
  const monitor = useRunMonitor();
  const { pathname } = useLocation();
  const run = monitor.activeRun;
  const running = isRunning(run);
  const [height, setHeight] = useState(() => tasksHeight(stored(HEIGHT_KEY)));
  const [folded, setFolded] = useState(() => stored(FOLDED_KEY) === "1");
  const [tab, setTab] = useState<"tasks" | "log">("tasks");
  const panel = useRef<HTMLElement | null>(null);

  // A task starts or its page opens: its log. The task is over and its page closed: the list.
  const onRunPage = pathname.startsWith("/runs/");
  const runId = run?.id ?? null;
  useEffect(() => {
    setTab(runId !== null && (running || onRunPage) ? "log" : "tasks");
    // Not when `running` alone changes: the end of a log stays readable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId, onRunPage]);

  const resize = (value: number) => {
    const next = tasksHeight(value, window.innerHeight * 0.7);
    setHeight(next);
    store(HEIGHT_KEY, String(next));
  };
  const fold = (value: boolean) => {
    setFolded(value);
    store(FOLDED_KEY, value ? "1" : "0");
  };
  const onDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (event.currentTarget.hasPointerCapture(event.pointerId) && panel.current) resize(panel.current.getBoundingClientRect().bottom - event.clientY);
  };
  const onResizeKey = (event: KeyboardEvent) => {
    const next = { ArrowUp: height + 16, ArrowDown: height - 16, Home: TASKS.max, End: TASKS.min }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    resize(next);
  };
  const show = (next: "tasks" | "log") => {
    setTab(next);
    if (folded) fold(false);
  };
  const shown = tab === "log" && run ? "log" : "tasks";
  const recent = [...status.runs].sort((a, b) => b.started_at.localeCompare(a.started_at) || b.id - a.id).slice(0, SHOWN);

  return (
    <section ref={panel} className="cs-tasks" aria-label={text.tasks.label} data-folded={folded ? "" : undefined} style={folded ? undefined : { height }}>
      {folded ? null : (
        <div
          role="separator"
          aria-orientation="horizontal"
          aria-label={text.tasks.resize}
          aria-valuenow={height}
          aria-valuemin={TASKS.min}
          aria-valuemax={TASKS.max}
          tabIndex={0}
          className="cs-tasks-resize"
          onPointerDown={(event) => {
            event.preventDefault();
            event.currentTarget.setPointerCapture(event.pointerId);
          }}
          onPointerMove={onDrag}
          onKeyDown={onResizeKey}
        />
      )}
      <div className="cs-tasks-bar">
        <button type="button" className="cs-tab" aria-pressed={!folded && shown === "tasks"} onClick={() => show("tasks")}>{text.tasks.tab}</button>
        {run ? <button type="button" className="cs-tab" aria-pressed={!folded && shown === "log"} onClick={() => show("log")} data-log-tab>{running ? text.tasks.live : text.tasks.log}</button> : null}
        <span className="cs-space" />
        <Link className="cs-link" to="/activity">{text.tasks.all}</Link>
        <button type="button" className="cs-fold" aria-expanded={!folded} aria-label={folded ? text.tasks.unfold : text.tasks.fold} title={folded ? text.tasks.unfold : text.tasks.fold} onClick={() => fold(!folded)}>
          <svg viewBox="0 0 16 16" aria-hidden data-open={folded ? undefined : ""}><path d="M3.5 10l4.5-4.5L12.5 10" fill="none" stroke="currentColor" strokeWidth="1.6" /></svg>
        </button>
      </div>
      {folded ? null : shown === "log" ? (
        <RunLog t={t} language={language} />
      ) : (
        <div className="cs-tasks-list">{recent.length ? <TaskTable runs={recent} t={t} language={language} /> : <p className="cs-empty">{text.tasks.none}</p>}</div>
      )}
    </section>
  );
}
