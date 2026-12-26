import { useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";

import { syncProxmoxInventory } from "../../api";
import type { Language, TranslationDictionary } from "../../i18n";
import type { ExternalDisk, VirtualMachine } from "../../types";
import { useErrorToast } from "../../ui/toast";
import { PHONE, useMedia } from "../../ui/useMedia";
import { useCommands } from "../../views/commands";
import { ChooseDatastoreDialog } from "../../views/datastores/ChooseDatastoreDialog";
import { TodoAction } from "../../views/dashboard/TodoAction";
import { useDashboard, type DashboardViewProps } from "../../views/dashboard/useDashboard";
import { fill } from "../../views/format";
import type { PlanningRequest } from "../../views/planning/PlanningView";
import { byNumber } from "../../views/resources/resourcesModel";
import { useConsole, useCopies } from "./ConsoleData";
import { groupOf, isPlanned, NEVER_LINES, nextStep, orderAttention, type Attention, type Mark, type NextStep } from "./consoleModel";
import { useBackupNow } from "./ConsoleShell";
import { capital, whenAt } from "./dates";
import { DiskTable } from "./DiskTable";
import { DiskIcon, MarkIcon } from "./icons";
import { MachineTable } from "./MachineTable";
import { consoleText, type ConsoleText } from "./text";

interface Line extends Attention {
  key: string;
  title: string;
  detail?: string;
  icon?: ReactNode;
  action: ReactNode;
}

/** Rows of the machine table on this page; the page "Machines" has them all. */
const MACHINES = 60;

export function ConsoleDashboard(props: DashboardViewProps) {
  const { t, language } = props;
  const text = consoleText(t);
  const { disks, vms, status, mode, now, staleDays, stateOf } = useConsole();
  const { todo } = useDashboard(props);
  const { copies } = useCopies();
  const [choosing, setChoosing] = useState(false);
  const [showExcluded, setShowExcluded] = useState(false);
  const say = text.attention;

  const machines = vms.filter((vm) => vm.external_id).sort(byNumber);
  const watched = machines.filter((vm) => !vm.ignored);
  const without = watched.filter((vm) => stateOf(vm).mark === "err");
  const known = disks.filter((disk) => disk.trusted && !disk.reject_reason);
  const link = (to: string, label: string, state?: unknown) => <Link to={to} state={state} className="cs-button">{label}</Link>;

  const lines: Line[] = [];
  if (!status.proxmoxConnected) lines.push({ kind: "proxmox_down", tone: "err", key: "proxmox", title: say.proxmox_down, detail: say.proxmox_downText, action: link("/integrations", say.connections) });
  if (!status.agentConnected) {
    const missing = !status.agentKnown;
    lines.push({
      kind: missing ? "agent_missing" : "agent_offline",
      tone: "err",
      key: "agent",
      title: missing ? say.agent_missing : say.agent_offline,
      detail: missing ? say.agent_missingText : say.agent_offlineText,
      action: link("/integrations", missing ? say.install : say.connections),
    });
  }
  if (!machines.length && status.proxmoxConnected) lines.push({ kind: "no_machine", tone: "warn", key: "machines", title: say.no_machine, detail: say.no_machineText, action: <ReadMachines t={t} label={say.readMachines} onDone={props.onChanged} /> });
  if (!known.length && status.agentConnected && !todo.some((line) => line.item.kind === "new_disk")) {
    lines.push({ kind: "no_disk", tone: "warn", key: "disks", title: say.no_disk, detail: say.no_diskText, action: link("/disks", say.openDisks) });
  }
  if (without.length > NEVER_LINES) {
    lines.push({
      kind: "never",
      tone: "err",
      key: "never",
      title: fill(say.neverMany, { n: without.length }),
      detail: `${without.slice(0, 5).map((vm) => vm.name).join(", ")}${without.length > 5 ? "…" : "."}`,
      action: link("/assets", say.showMachines),
    });
  } else {
    for (const vm of without) {
      const planned = isPlanned(vm, status.events);
      const damaged = stateOf(vm).reason === "only_damaged";
      lines.push({
        kind: "never",
        tone: "err",
        key: `never-${vm.id}`,
        title: fill(damaged ? say.only_damaged : say.never, { name: vm.name }),
        detail: damaged ? undefined : planned ? say.neverPlanned : say.neverUnplanned,
        action: planned || damaged ? <BackupMachine vm={vm} t={t} label={say.backup} /> : <PlanMachine vm={vm} t={t} />,
      });
    }
  }
  for (const line of todo) {
    const kind = line.item.kind;
    if (kind === "agent_offline") continue; // said above, with what it means
    const base = { key: line.key, kind, tone: line.item.tone };
    const own = <TodoAction line={line} t={t} onChanged={props.onChanged} onChoose={() => setChoosing(true)} linkClass="cs-button" repairClass="cs-button" />;
    if (kind === "new_disk") lines.push({ ...base, title: fill(say.new_disk, { name: line.item.label }), detail: say.new_diskText, action: link(line.item.href.replace("?disk=", "/"), say.review) });
    else if (kind === "recent_failure") {
      const run = [...props.runs].sort((a, b) => b.started_at.localeCompare(a.started_at))[0];
      lines.push({ ...base, title: fill(say.recent_failure, { name: line.item.label }), action: link(run ? `/runs/${run.id}` : "/activity", say.openTask) });
    } else if (kind === "disk_alert" && line.item.alert?.code === "rotation_stale") {
      const disk = disks.find((item) => item.id === line.diskId);
      lines.push({
        ...base,
        title: fill(say.stale, { name: line.item.label, days: Number(line.item.alert.params.days ?? staleDays) }),
        detail: disk?.connected ? say.placePlugged : disk?.location_note ? fill(say.place, { place: disk.location_note }) : undefined,
        action: link("/planning", say.plan, { planning: { diskSerials: disk ? [disk.serial_number] : [] } satisfies PlanningRequest }),
      });
    } else lines.push({ ...base, title: line.label.endsWith(".") ? line.label : `${line.label}.`, action: own });
  }
  const ordered = orderAttention(lines);

  const covered = watched.filter((vm) => vm.last_backup_at).length;
  const onDisks = watched.filter((vm) => vm.last_external_copy_at).length;
  const excluded = machines.length - watched.length;
  const more = watched.length > MACHINES;
  const listed = (showExcluded ? machines : watched).slice(0, MACHINES);
  return (
    <div className="cs-page" data-dashboard>
      <h1>{text.tree.overview}</h1>
      <h2 className="cs-phone-only">{say.title}</h2>
      <ul className="cs-attention" aria-label={say.title}>
        {ordered.map((line) => (
          <AttentionLine key={line.key} name={line.kind} mark={line.tone} icon={line.icon} title={line.title} detail={line.detail} action={line.action} />
        ))}
        {ordered.length ? null : <AttentionLine name="none" mark="ok" title={say.none} />}
        <NextLine t={t} language={language} step={nextStep(status.events, disks, status.runs, mode, now)} />
      </ul>

      {machines.length ? (
        <section>
          <h2>{mode === "pbs" ? fill(text.machines.titlePbs, { n: covered, total: watched.length, disks: onDisks }) : fill(text.machines.title, { n: covered, total: watched.length })}</h2>
          <MachineTable vms={listed} copies={copies} t={t} language={language} />
          {more ? <p className="cs-note"><Link className="cs-link" to="/assets">{fill(text.machines.showAll, { n: machines.length })}</Link></p> : null}
          {excluded && !showExcluded ? (
            <p className="cs-note">
              {excluded === 1 ? text.machines.excludedOne : fill(text.machines.excludedMany, { n: excluded })}{" "}
              <button type="button" className="cs-link" onClick={() => setShowExcluded(true)}>{text.machines.showExcluded}</button>
            </p>
          ) : null}
        </section>
      ) : null}

      {known.length ? (
        <section>
          <h2>{text.disks.title}</h2>
          <DiskTable disks={known} t={t} language={language} />
        </section>
      ) : null}
      <ChooseDatastoreDialog open={choosing} missing={props.missingDatastore ?? null} onClose={() => setChoosing(false)} onChanged={props.onChanged ?? (() => undefined)} language={language} t={t} />
    </div>
  );
}

function AttentionLine({ name, mark, icon, title, detail, action }: { name: string; mark: Mark; icon?: ReactNode; title: string; detail?: string; action?: ReactNode }) {
  return (
    <li data-attention={name}>
      {icon ?? <MarkIcon mark={mark} />}
      <p>
        <b>{title}</b> {detail ? <span>{detail}</span> : null}
      </p>
      {action ? <span className="cs-actions">{action}</span> : null}
    </li>
  );
}

/** Always there: the next backup, and what to do until then. */
function NextLine({ step, t, language }: { step: NextStep | null; t: TranslationDictionary; language: Language }) {
  const text = consoleText(t);
  const { disks, status, now } = useConsole();
  const commands = useCommands();
  const phone = useMedia(PHONE);
  const say = text.next;
  if (!step) return <AttentionLine name="next" mark="wait" title={say.none} detail={say.noneText} action={<Link to="/planning" state={{ planning: {} }} className="cs-button">{say.plan}</Link>} />;
  const byId = (id: number | undefined) => disks.find((disk) => disk.id === id);
  const busy = status.runs.some((run) => run.status === "running" || run.status === "pending");
  const eject = byId(step.eject[0]?.id);
  const next = byId(step.disk?.id);
  const action =
    eject && !busy && status.agentConnected ? (
      <button type="button" className="cs-button" onClick={() => commands.eject(eject)} data-next="eject" aria-label={fill(say.eject, { disk: eject.display_name })}>{phone ? say.ejectShort : fill(say.eject, { disk: eject.display_name })}</button>
    ) : step.need === "prepare" && next ? (
      <button type="button" className="cs-button" onClick={() => commands.direct("prepare", next)} data-next="prepare">{fill(say.prepareAction, { disk: next.display_name })}</button>
    ) : (
      <Link to="/planning" className="cs-button">{say.show}</Link>
    );
  return (
    <AttentionLine
      name="next"
      mark="wait"
      icon={<DiskIcon disk={next} plugged={step.need === "nothing" || step.need === "prepare"} />}
      title={fill(say.title, { when: whenAt(step.at, language, now, text), disk: step.diskName })}
      detail={stepSentence(step, text)}
      action={action}
    />
  );
}

/** "Eject Blue vault, then plug in Green vault." */
export function stepSentence(step: NextStep, text: ConsoleText): string {
  const say = text.next;
  if (step.need === "nothing") return fill(say.ready, { disk: step.diskName });
  const parts = [
    ...step.eject.map((disk) => fill(say.eject, { disk: disk.name })),
    ...step.unplug.map((disk) => fill(say.unplug, { disk: disk.name })),
    fill(say[step.need], { disk: step.diskName }),
  ].map((part) => part.charAt(0).toLowerCase() + part.slice(1));
  const last = parts[parts.length - 1];
  return capital(parts.length > 1 ? fill(say.then, { first: parts.slice(0, -1).join(", "), second: last }) : fill(say.only, { first: last }));
}

/** Opens the next planning with the machine ticked, or a new one when there is none. */
export function PlanMachine({ vm, t }: { vm: VirtualMachine; t: TranslationDictionary }) {
  const { status, disks, mode, now } = useConsole();
  const phone = useMedia(PHONE);
  const say = consoleText(t).attention;
  const eventId = nextStep(status.events, disks, status.runs, mode, now)?.eventId;
  return <Link to="/planning" state={{ planning: { eventId, vmGroups: [groupOf(vm)] } satisfies PlanningRequest }} className="cs-button" aria-label={say.addToPlanning}>{phone ? say.addShort : say.addToPlanning}</Link>;
}

export function BackupMachine({ vm, t, label, className = "cs-button" }: { vm: VirtualMachine; t: TranslationDictionary; label: string; className?: string }) {
  const backup = useBackupNow(t, { group: groupOf(vm), name: vm.name });
  return <button type="button" className={className} onClick={backup} data-backup-machine={vm.external_id}>{label}</button>;
}

function ReadMachines({ t, label, onDone }: { t: TranslationDictionary; label: string; onDone?: () => Promise<void> | void }) {
  const [busy, setBusy] = useState(false);
  const toastError = useErrorToast(t);
  async function read() {
    setBusy(true);
    try {
      await syncProxmoxInventory();
      await onDone?.();
    } catch (error) {
      toastError(error);
    } finally {
      setBusy(false);
    }
  }
  return <button type="button" className="cs-button" disabled={busy} onClick={() => void read()}>{label}</button>;
}
