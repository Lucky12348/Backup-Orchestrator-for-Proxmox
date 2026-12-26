import { useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import type { Language, TranslationDictionary } from "../../i18n";
import { isRunning } from "../../runs/runModel";
import { useActiveRun } from "../../runs/useActiveRun";
import { CONFIGURATION, navLabel, OVERVIEW } from "../../shell/nav";
import type { ExternalDisk, VirtualMachine } from "../../types";
import { useContextMenu, type MenuAction } from "../../ui/ActionMenu";
import { fill } from "../../views/format";
import { useDiskMenu } from "../../views/disks/diskMenu";
import { diskRows, inTab, type DiskUiStatus } from "../../views/disks/diskModel";
import { byNumber, editableJobs } from "../../views/resources/resourcesModel";
import { useMachineMenu } from "../../views/resources/useMachineMenu";
import { useConsole } from "./ConsoleData";
import { currentRow, FILTER_FROM, groupOf, machineInRun, treeMove, treeRows, type TreeGroup, type TreeItem, type TreeRow } from "./consoleModel";
import { DiskIcon, MarkIcon } from "./icons";
import { machineStateText } from "./machineText";
import { store, stored } from "./stored";
import { consoleText } from "./text";

interface Node extends TreeItem {
  icon?: ReactNode;
  /** The name alone: `label` also holds the number, for the filter. */
  text: ReactNode;
  note?: string;
  vm?: VirtualMachine;
  disk?: ExternalDisk;
}

const CLOSED_KEY = "pbo:console-closed";

/** Everything PBO follows, always in sight: the machines with their state, the disks, the pages. */
export function ConsoleTree({ t, language, onNavigate }: { t: TranslationDictionary; language: Language; onNavigate?: () => void }) {
  const text = consoleText(t);
  const { vms, disks, status, actions, stateOf } = useConsole();
  const active = useActiveRun(t);
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [closed, setClosed] = useState<Set<string>>(() => new Set((stored(CLOSED_KEY) ?? "").split(",").filter(Boolean)));
  const [query, setQuery] = useState("");
  const [focused, setFocused] = useState<string | null>(null);
  const list = useRef<HTMLDivElement | null>(null);
  const machineMenu = useMachineMenu({ targetJob: editableJobs(status.jobs)[0], language, t, ...actions });

  const machines = useMemo(() => [...vms].filter((vm) => vm.external_id).sort(byNumber), [vms]);
  const machineIcon = (vm: VirtualMachine) => {
    const doing = active ? machineInRun(active.run, groupOf(vm)) : null;
    if (doing) return <MarkIcon mark={doing === "running" ? "run" : "wait"} label={text.run.states[doing === "running" ? "running" : "pending"]} />;
    return <MarkIcon mark={stateOf(vm).mark} label={machineStateText(stateOf(vm), text)} />;
  };
  const top: Node[] = [{ id: "overview", label: text.tree.overview, text: text.tree.overview, to: "/" }];
  if (active && isRunning(active.run)) top.push({ id: "run", label: text.runShort[active.kind], text: text.runShort[active.kind], to: `/runs/${active.run.id}`, icon: <MarkIcon mark="run" /> });
  const note = (state: DiskUiStatus) => (state === "new" ? text.tree.toReview : state === "approved" || state === "running" || state === "ignored" ? text.tree.plugged : undefined);
  const groups: TreeGroup<Node>[] = [
    {
      key: "machines",
      label: text.tree.machines,
      to: "/assets",
      items: machines.map((vm) => ({
        id: `machine-${vm.external_id}`,
        label: `${vm.external_id} ${vm.name}`,
        text: <><span className="cs-number">{vm.external_id}</span> {vm.name}</>,
        to: `/machines/${vm.external_id}`,
        icon: machineIcon(vm),
        vm,
      })),
    },
    {
      key: "disks",
      label: text.tree.disks,
      to: "/disks",
      items: diskRows(disks, status.runs)
        .filter((row) => row.status !== "hidden" && (row.disk.trusted || inTab(row.status, row.disk, "plugged")))
        .sort((a, b) => a.disk.display_name.localeCompare(b.disk.display_name))
        .map(({ disk, status: state }) => ({
          id: `disk-${disk.id}`,
          label: disk.display_name,
          text: disk.display_name,
          to: `/disks/${disk.id}`,
          icon: <DiskIcon disk={disk} plugged={Boolean(note(state))} />,
          note: note(state),
          disk,
        })),
    },
    {
      key: "manage",
      label: text.tree.manage,
      items: [...OVERVIEW.slice(3), CONFIGURATION[1], CONFIGURATION[0], CONFIGURATION[2]].map((entry) => ({ id: entry.key, label: navLabel(entry.key, t), text: navLabel(entry.key, t), to: entry.to })),
    },
  ];
  const rows = treeRows(top, groups, closed, query);
  // A page inside a folded group: its group is the one shown as current.
  const all = treeRows(top, groups, new Set<string>());
  const here = currentRow(all, pathname);
  const hidden = here !== null && !rows.some((row) => row.id === here);
  const hereRow = all.find((row) => row.id === here);
  const current = hidden && hereRow?.kind === "item" ? hereRow.group : here;
  const tabStop = rows.some((row) => row.id === focused) ? focused : rows.some((row) => row.id === current) ? current : (rows[0]?.id ?? null);

  function toggle(key: string) {
    const next = new Set(closed);
    if (!next.delete(key)) next.add(key);
    setClosed(next);
    store(CLOSED_KEY, [...next].join(","));
  }
  function open(row: TreeRow<Node>) {
    const to = row.kind === "group" ? row.group.to : row.item.to;
    if (!to) return toggle(row.id);
    navigate(to);
    onNavigate?.();
  }
  function onKeyDown(event: KeyboardEvent, row: TreeRow<Node>) {
    if (event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      open(row);
      return;
    }
    const move = treeMove(rows, row.id, event.key);
    if (!move) return;
    event.preventDefault();
    if ("toggle" in move) return toggle(move.toggle);
    setFocused(move.focus);
    list.current?.querySelector<HTMLElement>(`[data-tree="${CSS.escape(move.focus)}"]`)?.focus();
  }

  return (
    <>
      {machines.length >= FILTER_FROM ? (
        <div className="cs-tree-filter">
          <input type="search" value={query} placeholder={text.tree.filter} aria-label={text.tree.filter} onChange={(event) => setQuery(event.target.value)} />
        </div>
      ) : null}
      <div ref={list} role="tree" aria-label={text.tree.label} className="cs-tree-list">
        {rows.map((row) => (
          <TreeLine
            key={row.id}
            row={row}
            t={t}
            current={row.id === current}
            tabIndex={row.id === tabStop ? 0 : -1}
            onFocus={() => setFocused(row.id)}
            onOpen={() => open(row)}
            onToggle={() => toggle(row.id)}
            onKeyDown={(event) => onKeyDown(event, row)}
            machineMenu={machineMenu}
          />
        ))}
      </div>
      {query && !rows.length ? <p className="cs-tree-empty">{text.tree.noMatch}</p> : null}
    </>
  );
}

function TreeLine({
  row,
  t,
  current,
  tabIndex,
  onFocus,
  onOpen,
  onToggle,
  onKeyDown,
  machineMenu,
}: {
  row: TreeRow<Node>;
  t: TranslationDictionary;
  current: boolean;
  tabIndex: number;
  onFocus: () => void;
  onOpen: () => void;
  onToggle: () => void;
  onKeyDown: (event: KeyboardEvent) => void;
  machineMenu: (vm: VirtualMachine) => MenuAction[];
}) {
  const { status } = useConsole();
  const node = row.kind === "item" ? row.item : null;
  const diskMenu = useDiskMenu(node?.disk, t, status.runs);
  const menu = useContextMenu(node?.vm ? machineMenu(node.vm) : diskMenu, fill(t.menu.label, { name: node?.label ?? "" }));
  return (
    <>
      <div
        role="treeitem"
        aria-level={row.level}
        aria-expanded={row.kind === "group" ? row.open : undefined}
        aria-selected={current}
        aria-current={current ? "page" : undefined}
        tabIndex={tabIndex}
        data-tree={row.id}
        data-kind={row.kind}
        data-level={row.level}
        title={node && typeof node.label === "string" ? node.label : undefined}
        {...menu.props}
        onKeyDown={(event) => {
          onKeyDown(event);
          if (!event.defaultPrevented) menu.props.onKeyDown(event);
        }}
        onFocus={onFocus}
        onClick={onOpen}
      >
        {row.kind === "group" ? (
          <>
            <span
              className="cs-tree-toggle"
              aria-hidden
              onClick={(event) => {
                event.stopPropagation();
                onToggle();
              }}
            >
              <svg viewBox="0 0 16 16" data-open={row.open ? "" : undefined}><path d="M6 4l4.5 4L6 12z" fill="currentColor" /></svg>
            </span>
            <span className="cs-tree-label">{row.group.label}</span>
          </>
        ) : (
          <>
            {row.item.icon}
            <span className="cs-tree-label">{row.item.text}</span>
            {row.item.note ? <span className="cs-tree-note">{row.item.note}</span> : null}
          </>
        )}
      </div>
      {menu.panel}
    </>
  );
}
