import { useRef, useState } from "react";
import { Link } from "react-router-dom";

import type { Language } from "../../i18n";
import { useActiveRun } from "../../runs/useActiveRun";
import { PageBar } from "../../shell/areas";
import { ChooseDatastoreDialog } from "../../views/datastores/ChooseDatastoreDialog";
import { TodoAction } from "../../views/dashboard/TodoAction";
import { useDashboard, type DashboardViewProps } from "../../views/dashboard/useDashboard";
import { DiskMark } from "../../views/disks/DiskTag";
import { fill } from "../../views/format";
import { daysSince } from "../../views/resources/matrixModel";
import { byNumber } from "../../views/resources/resourcesModel";
import { useResources } from "../../views/resources/useResources";
import { BackupButton, RestoreButton } from "./actions";
import { MachineMatrix } from "./MachineMatrix";
import { consequence } from "./model";
import { RunBoard } from "./RunBoard";
import { matrixText, type MatrixText } from "./text";
import { Timeline } from "./Timeline";

const nothing = () => undefined;

/** Dashboard of "matrix": the table is the screen. */
export function MatrixDashboard(props: DashboardViewProps) {
  const { disks, runs, vms = [], language, t, machineActions } = props;
  const { text: common, now, protection, infrastructure, rotation, todo } = useDashboard(props);
  const { resourceMenu } = useResources({ vms, jobs: machineActions?.jobs ?? [], onIgnore: machineActions?.onIgnore ?? nothing, onJobSelection: machineActions?.onJobSelection ?? nothing, language, t, now: props.now });
  const text = matrixText(t);
  const active = useActiveRun(t);
  const [choosing, setChoosing] = useState(false);
  const todoTitle = useRef<HTMLHeadingElement | null>(null);
  const watched = vms.filter((vm) => !vm.ignored).sort(byNumber);
  const Title = active ? "h2" : "h1"; // the task in progress is the title then

  return (
    <div className="mx-page mx-dashboard" data-state={active ? "running" : "idle"}>
      {active ? <RunBoard active={active} language={language} t={t} /> : null}
      <PageBar className="mx-head">
        <div>
          <Title>{text.title}</Title>
          <p className="mx-lead">
            {props.pveConnected ? null : <span data-tone="err">{text.stale} </span>}
            {sentence(watched, now, language, text)}
            {todo.length ? (
              <>
                {" "}
                <button
                  type="button"
                  className="mx-link"
                  onClick={() => {
                    todoTitle.current?.scrollIntoView({ block: "center" });
                    todoTitle.current?.focus({ preventScroll: true });
                  }}
                >
                  {todo.length === 1 ? text.todoCount.one : fill(text.todoCount.many, { n: todo.length })}
                </button>
              </>
            ) : null}
          </p>
        </div>
        {active ? null : (
          <span className="mx-actions">
            <RestoreButton t={t} />
            <BackupButton runs={runs} t={t} />
          </span>
        )}
      </PageBar>

      {watched.length ? (
        <MachineMatrix machines={watched} vms={vms} disks={disks} runs={runs} menu={(vm) => resourceMenu(vm).filter((action) => action.key !== "copies")} now={now} language={language} t={t} />
      ) : null}
      {protection.ignored > 0 ? (
        <p className="mx-note">
          {protection.ignored === 1 ? common.ignoredOne : fill(common.ignored, { n: protection.ignored })}
          {infrastructure > 0 ? ` (${fill(common.infrastructure, { n: infrastructure })})` : null}
          {". "}
          <Link to="/assets" className="mx-link">
            {common.reinclude}
          </Link>
        </p>
      ) : null}

      <Timeline runs={runs} rotation={rotation} now={now} language={language} t={t} />

      <section className="mx-todo" aria-labelledby="mx-todo">
        <h2 id="mx-todo" ref={todoTitle} tabIndex={-1}>
          {text.todo}
        </h2>
        {todo.length ? (
          <ul>
            {todo.map((line) => (
              <li key={line.key} data-todo={line.name}>
                {line.diskId === undefined ? null : <DiskMark id={line.diskId} t={t} />}
                <span data-tone={line.item.tone === "err" ? "err" : undefined}>{line.label}</span>
                <span className="mx-todo-action">
                  <TodoAction line={line} t={t} onChanged={props.onChanged} onChoose={() => setChoosing(true)} linkClass="mx-link" />
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mx-note">{common.todoEmpty}</p>
        )}
      </section>
      <ChooseDatastoreDialog open={choosing} missing={props.missingDatastore ?? null} onClose={() => setChoosing(false)} onChanged={() => props.onChanged?.()} language={language} t={t} />
    </div>
  );
}

/** What would be left if the server failed now, from the copies PBO knows. */
export function sentence(machines: Parameters<typeof consequence>[0], now: Date, language: Language, text: MatrixText): string {
  const { total, without, from, to } = consequence(machines);
  if (!total) return text.noMachine;
  if (without.length === total) return text.crash.nothing;
  const date = (value: Date, alone: boolean) => {
    const days = daysSince(value, now);
    const fr = language === "fr";
    if (days < 2) return `${alone && fr ? "d’" : ""}${days ? text.yesterday : text.today}`;
    const day = new Intl.DateTimeFormat(fr ? "fr-FR" : "en-GB", { day: "numeric", month: "long", year: value.getFullYear() === now.getFullYear() ? undefined : "numeric" }).format(value);
    return fr ? `${alone ? "du" : "le"} ${day}` : day;
  };
  const base = !from || !to ? text.crash.unknown : daysSince(from, to) === 0 ? fill(text.crash.one, { date: date(to, true) }) : fill(text.crash.range, { from: date(from, false), to: date(to, false) });
  const [name, other] = without;
  const missing = !without.length ? "" : without.length === 1 ? fill(text.without.one, { name }) : without.length === 2 ? fill(text.without.two, { name, other }) : fill(text.without.many, { n: without.length });
  return [base, missing].filter(Boolean).join(" ");
}
