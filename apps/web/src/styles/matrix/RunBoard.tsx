import type { CSSProperties } from "react";

import type { Language, TranslationDictionary } from "../../i18n";
import { CancelRunButton } from "../../runs/CancelRun";
import { liveFacts, shortFacts } from "../../runs/runFacts";
import { useRunMonitor } from "../../runs/RunMonitor";
import type { ActiveRun } from "../../runs/useActiveRun";
import { formatPercent } from "../../units";
import { useDisk } from "../../views/disks/DiskTag";
import { diskColor } from "../../views/disks/diskProfile";
import { fill } from "../../views/format";
import { matrixText } from "./text";

/** The task in progress: one row per machine, each one fills (matrice-telephone). */
export function RunBoard({ active, language, t }: { active: ActiveRun; language: Language; t: TranslationDictionary }) {
  const text = matrixText(t);
  const monitor = useRunMonitor();
  const disk = useDisk({ id: active.run.disk_id });
  // Nothing copied machine by machine right now (eject, retention, restore…): the task itself is the row.
  const current = active.rows.some((row) => row.state === "running") ? null : (
    <Row name={active.machine ?? active.disk} state="running" percent={active.percent} facts={liveFacts(active, language)} language={language} />
  );
  return (
    <section className="mx-run" aria-labelledby="mx-run" data-run={active.run.id}>
      <header className="mx-head">
        <div>
          <h1 id="mx-run">{text.running[active.kind]}</h1>
          <p className="mx-lead">
            {disk ? <span data-disk-color={diskColor(disk.color) ?? "none"} data-disk-swatch="sm" /> : null}
            {fill(text.progress, { disk: active.disk, pct: formatPercent(active.percent, language) })}
            {active.run.disk_id === null ? "" : `. ${text.keep}`}
          </p>
        </div>
        <span className="mx-actions">
          <button type="button" className="mx-button mx-light" onClick={() => monitor.openRun(active.run.id)} data-run-log>
            {text.log}
          </button>
          <CancelRunButton run={active.run} t={t} onDone={monitor.refresh} className="mx-button" />
        </span>
      </header>
      <ul className="mx-run-list">
        {current}
        {active.rows.map((row) => (
          <Row
            key={row.group}
            name={active.machineOf(row)}
            state={row.state}
            percent={row.state === "running" ? row.machine?.percent ?? null : null}
            facts={row.state === "running" ? liveFacts(active, language) || shortFacts(row, t, language) : shortFacts(row, t, language)}
            language={language}
          />
        ))}
        {active.pending ? (
          <li className="mx-run-row" data-resource="pending">
            <span>{active.pending === 1 ? text.waiting.one : fill(text.waiting.many, { n: active.pending })}</span>
          </li>
        ) : null}
      </ul>
    </section>
  );
}

function Row({ name, state, percent, facts, language }: { name: string; state: string; percent: number | null; facts: string; language: Language }) {
  if (state !== "running") {
    return (
      <li className="mx-run-row" data-resource={state}>
        <span className="mx-run-name">{name}</span>
        <span className="mx-run-facts">{facts}</span>
      </li>
    );
  }
  const inside = (
    <>
      <span className="mx-run-name">{name}</span>
      <span className="mx-run-facts">{facts}</span>
      <b className="mx-run-percent">{percent === null ? "" : formatPercent(percent, language)}</b>
    </>
  );
  // The text is there twice, one colour on each side of the filling edge.
  return (
    <li className="mx-run-row" data-resource="running" style={{ "--done": `${percent ?? 0}%` } as CSSProperties}>
      <span className="mx-run-face">{inside}</span>
      <span className="mx-run-face mx-run-filled" aria-hidden>
        {inside}
      </span>
    </li>
  );
}
