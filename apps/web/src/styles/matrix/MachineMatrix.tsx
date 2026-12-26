import { useState, type CSSProperties, type KeyboardEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";

import type { Language, TranslationDictionary } from "../../i18n";
import type { ExternalBackupRun, ExternalDisk, VirtualMachine } from "../../types";
import { ActionMenuArea, ActionMenuButton, type MenuAction } from "../../ui/ActionMenu";
import { formatGib, formatPercent } from "../../units";
import { useDiskState } from "../../views/disks/DirectPanel";
import { diskRows, usagePercent } from "../../views/disks/diskModel";
import { diskColor } from "../../views/disks/diskProfile";
import { useStaleDays } from "../../views/disks/useStaleDays";
import { fill, formatWhen, serverDate } from "../../views/format";
import { daysSince, matrixColumns, type Column } from "../../views/resources/matrixModel";
import { MachineCopiesDialog, type CopiesTarget } from "../../views/restore/MachineCopiesDialog";
import { freshLimit, freshness } from "./model";
import { matrixText, type MatrixText } from "./text";

const counted = (forms: { one: string; many: string }, n: number) => (n === 1 ? forms.one : fill(forms.many, { n }));

export interface ExtraColumn {
  key: string;
  label: string;
  cell: (vm: VirtualMachine) => ReactNode;
}

/** Machines by disks: how old the copies are, and how many. The dashboard and Resources both are this table. */
export function MachineMatrix({
  machines,
  vms,
  disks,
  runs,
  menu,
  selection,
  extra = [],
  now,
  language,
  t,
}: {
  /** The rows shown. */
  machines: VirtualMachine[];
  /** Every machine: the columns do not follow the filters. */
  vms: VirtualMachine[];
  disks: readonly ExternalDisk[];
  runs: ExternalBackupRun[];
  menu: (vm: VirtualMachine) => MenuAction[];
  selection?: { selected: Set<number>; toggle: (id: number) => void; all: boolean; toggleAll: () => void };
  extra?: ExtraColumn[];
  now: Date;
  language: Language;
  t: TranslationDictionary;
}) {
  const text = matrixText(t);
  const staleDays = useStaleDays();
  const [target, setTarget] = useState<CopiesTarget | null>(null);
  const rows = diskRows([...disks], runs);
  const columns = matrixColumns(rows, vms);
  const stateOf = useDiskState(t);

  const caption = (column: Column) => {
    const row = rows.find((item) => item.disk.id === column.id);
    if (!row) return text.unlisted;
    const state = stateOf(row.disk, row.status).label;
    const percent = usagePercent(row.disk);
    const words = percent === null ? state : fill(text.full, { state, pct: formatPercent(percent, language) });
    return words.charAt(0).toLowerCase() + words.slice(1);
  };

  return (
    <>
      <div className="mx-frame" tabIndex={0} role="region" aria-label={text.title}>
        <table className="mx-matrix" style={{ "--columns": columns.length, "--extra": extra.length } as CSSProperties} onKeyDown={onArrow}>
          <thead>
            <tr>
              <th scope="col" className="mx-name">
                <span>
                  {selection ? <input type="checkbox" aria-label={t.resourcesV2.selectAll} checked={selection.all} onChange={selection.toggleAll} /> : null}
                  {text.machine}
                </span>
              </th>
              {columns.map((column) => (
                <th key={column.id} scope="col" className="mx-disk" data-column={column.id}>
                  <Link to={`/disks/${column.id}`} title={column.name}>
                    <span data-disk-color={diskColor(column.color) ?? "none"} data-disk-swatch="sm" />
                    <b>{column.name}</b>
                  </Link>
                  <span>{caption(column)}</span>
                </th>
              ))}
              <th scope="col" className="mx-size">{text.size}</th>
              {extra.map((column) => (
                <th key={column.key} scope="col" className="mx-extra">
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {machines.map((vm) => (
              <ActionMenuArea key={vm.id} as="tr" actions={menu(vm)} label={fill(t.menu.label, { name: vm.name })} data-vm={vm.id} data-off={vm.ignored ? "" : undefined} tabIndex={-1}>
                <th scope="row" className="mx-name">
                  <span>
                    {selection ? <input type="checkbox" aria-label={fill(t.resourcesV2.selectOne, { name: vm.name })} checked={selection.selected.has(vm.id)} onChange={() => selection.toggle(vm.id)} /> : null}
                    <span className="mx-id">{vm.external_id ?? ""}</span>
                    <button type="button" title={fill(text.allCopies, { machine: vm.name })} onClick={() => setTarget({ vm })} data-machine>
                      {vm.name}
                    </button>
                    <ActionMenuButton actions={menu(vm)} label={fill(t.menu.label, { name: vm.name })} />
                  </span>
                </th>
                {columns.map((column) => (
                  <td key={column.id} className="mx-cell-box">
                    <Cell vm={vm} column={column} staleDays={staleDays} now={now} language={language} t={t} onOpen={() => setTarget({ vm, disk: column })} />
                  </td>
                ))}
                <td className="mx-size">{formatGib(vm.size_gb, language)}</td>
                {extra.map((column) => (
                  <td key={column.key} className="mx-extra">
                    {column.cell(vm)}
                  </td>
                ))}
              </ActionMenuArea>
            ))}
          </tbody>
        </table>
      </div>
      {columns.length ? <Legend staleDays={staleDays} text={text} /> : null}
      <MachineCopiesDialog target={target} vms={vms} onClose={() => setTarget(null)} language={language} t={t} />
    </>
  );
}

function Cell({ vm, column, staleDays, now, language, t, onOpen }: { vm: VirtualMachine; column: Column; staleDays: number; now: Date; language: Language; t: TranslationDictionary; onOpen: () => void }) {
  const text = matrixText(t);
  const copy = (vm.external_copies ?? []).find((item) => item.disk_id === column.id);
  const state = freshness(copy, now, staleDays);
  if (!copy || state === "none") return <span className="mx-cell" data-fresh="none">{text.noCopy}</span>;
  const days = copy.newest ? daysSince(serverDate(copy.newest), now) : null;
  const age = days === null ? "" : days === 0 ? text.age.today : days === 1 ? text.age.yesterday : fill(text.age.days, { n: days });
  const count = copy.damaged ? counted(text.damaged, copy.damaged) : copy.versions === null ? "" : counted(text.copies, copy.versions);
  // Where the information comes from, and when it was read.
  const read = fill(copy.source === "runs" ? t.resourcesV2.copyFromRuns : t.resourcesV2.copyAsOf, { when: formatWhen(copy.source === "runs" ? copy.newest : copy.cached_at, language, now, t.dashboardV2) });
  const what = [age, count].filter(Boolean).join(", ");
  return (
    <button type="button" className="mx-cell" data-fresh={state} data-damaged={copy.damaged ? "" : undefined} aria-haspopup="dialog" aria-label={fill(text.cell, { machine: vm.name, disk: column.name, what })} title={read} onClick={onOpen}>
      <b>{age}</b>
      <span>{count}</span>
    </button>
  );
}

function Legend({ staleDays, text }: { staleDays: number; text: MatrixText }) {
  const fresh = freshLimit(staleDays);
  return (
    <div className="mx-legend">
      <span>{text.legendTitle}</span>
      <ul>
        <li><i data-fresh="fresh" />{fresh === 1 ? text.legend.freshOne : fill(text.legend.fresh, { n: fresh })}</li>
        {staleDays - fresh > 1 ? <li><i data-fresh="middle" />{text.legend.middle}</li> : null}
        <li><i data-fresh="old" />{staleDays === 1 ? text.legend.oldOne : fill(text.legend.old, { n: staleDays })}</li>
        <li><i data-fresh="none" />{text.legend.none}</li>
      </ul>
      {staleDays > 1 ? <Link to="/settings#backups">{fill(text.legendWhy, { n: staleDays })}</Link> : null}
    </div>
  );
}

/** Arrow keys go from a cell (or a machine) to the next one that opens something. */
function onArrow(event: KeyboardEvent<HTMLTableElement>) {
  const step = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[event.key];
  const from = (event.target as HTMLElement).closest<HTMLElement>("button.mx-cell, [data-machine]");
  if (!step || !from) return;
  event.preventDefault(); // the frame does not scroll by itself: the focus moves it
  const lines = [...event.currentTarget.tBodies[0].rows];
  let line = lines.indexOf(from.closest("tr") as HTMLTableRowElement);
  let column = (from.closest("th, td") as HTMLTableCellElement).cellIndex;
  for (;;) {
    line += step[0];
    column += step[1];
    const cell = lines[line]?.cells[column];
    if (!cell) return;
    const next = cell.querySelector<HTMLElement>("button.mx-cell, [data-machine]");
    if (next) return next.focus();
  }
}
