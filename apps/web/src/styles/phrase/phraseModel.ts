// Interface style "phrase": the sentence, its colour, its details and its
// actions, from what PBO knows. Pure (node:test), no React.

import type { Language } from "../../i18n";
import { serverDate } from "../../views/format.ts";
import { daysSince, isUsable, type CopyLike } from "../../views/resources/matrixModel.ts";

/** run: blue; unknown and idle: neutral; fail: red; warn: yellow; ok: green. */
export type Tone = "run" | "unknown" | "fail" | "idle" | "warn" | "ok";

export type PhraseAction =
  | { key: "log" | "cancel" | "restore"; label: string }
  | { key: "backup" | "run"; label: string; id: number }
  | { key: "link"; label: string; href: string };

export interface Phrase {
  tone: Tone;
  title: string;
  detail: string;
  /** Two at most, the most useful first. */
  actions: PhraseAction[];
}

export interface DoneBackup {
  id: number;
  disk: string;
  at: string;
  /** Null: not known. */
  machines: number | null;
  /** Every machine of this backup was read back without an error. */
  verified: boolean;
}

export interface PhraseData {
  now: Date;
  /** Settings › Backups: a disk, or a copy, is late from this number of days. */
  staleDays: number;
  active: { kind: "backup" | "eject" | "verify" | "repair" | "restore"; disk: string; /** No disk in this task (restore from PBS). */ diskless: boolean; machine: string | null; done: number; total: number; stopping: boolean; cancellable: boolean } | null;
  /** Undefined: this installation has none. */
  links: { pve: boolean; pbs?: boolean; agent?: boolean };
  machines: { name: string; ignored: boolean; external_copies?: CopyLike[] }[];
  /** Backup disks PBO knows, and a disk nobody has decided on yet. */
  trustedDisks: number;
  newDisk: { id: number; name: string } | null;
  /** A disk that can receive a backup right now. */
  ready: { id: number; name: string } | null;
  alerts: { disk_id: number; disk_name: string | null; code: string; params: Record<string, unknown> }[];
  /** "To do", as the dashboard writes it. */
  todo: { label: string; href: string }[];
  /** Newest backup that ended, cancelled ones left out. */
  lastFailed: { id: number; disk: string; at: string } | null;
  lastSuccess: DoneBackup | null;
}

const LONG_NAME = 24;
const short = (name: string) => name.length <= LONG_NAME;
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

const NUMBERS: Record<Language, string[]> = {
  en: ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"],
  fr: ["aucune", "une", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix"],
};
const number = (n: number, language: Language) => NUMBERS[language][n] ?? String(n);

/** "today", "yesterday", "on Wednesday", "on 14 December". */
function day(iso: string, now: Date, language: Language): string {
  const date = serverDate(iso);
  const days = daysSince(date, now);
  const fr = language === "fr";
  if (days === 0) return fr ? "aujourd’hui" : "today";
  if (days === 1) return fr ? "hier" : "yesterday";
  const format = (options: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat(fr ? "fr-FR" : "en-GB", options).format(date);
  if (days < 7) return fr ? format({ weekday: "long" }) : `on ${format({ weekday: "long" })}`;
  const label = format({ day: "numeric", month: "long", year: date.getFullYear() === now.getFullYear() ? undefined : "numeric" });
  return fr ? `le ${label}` : `on ${label}`;
}

/** The longest name kept whole on a phone, at the size of the sentence. */
const WHOLE_NAME = 22;

/** "dev-debian" never ends a line at its hyphen (word joiner); a longer name still may. */
export function unbroken(text: string): string {
  return text.replace(/\S+/g, (word) => (word.length <= WHOLE_NAME ? word.replace(/(?<=[\p{L}\d])-(?=[\p{L}\d])/gu, "-\u2060") : word));
}

/** Letters of the longest piece that stays on one line. */
export function longestPiece(text: string): number {
  return Math.max(...unbroken(text).split(/\s+|-(?!\u2060)/).map((piece) => piece.replace(/\u2060/g, "").length));
}

/** Every sentence, in both languages: a sentence is written whole, never glued from words. */
interface Words {
  keepPlugged: (what: string, disk: string | null) => string;
  running: Record<"backup" | "verify" | "repair", string>;
  stopping: string;
  ejecting: string;
  restoring: (machine: string | null) => string;
  copied: (done: number, total: number) => string;
  checked: (done: number, total: number) => string;
  ejectDetail: (disk: string) => string;
  restoreDetail: string;
  down: Record<"pve" | "pbs" | "agent", string>;
  downMany: string;
  cannotKnow: string;
  lastSuccess: (disk: string, when: string) => string;
  noSuccess: string;
  failed: string;
  failedDetail: (disk: string, when: string) => string;
  damaged: (n: number) => string;
  damagedDetail: (n: number, machine: string | null, disk: string) => string;
  verifyFailed: string;
  verifyFailedDetail: (disk: string) => string;
  noAgent: string;
  noAgentDetail: string;
  noMachine: string;
  noMachineDetail: string;
  allIgnored: string;
  allIgnoredDetail: string;
  newDisk: string;
  newDiskDetail: (disk: string) => string;
  noDisk: string;
  noDiskDetail: string;
  noCopy: string;
  noCopyReady: (disk: string) => string;
  noCopyPlug: string;
  except: (names: string[]) => string;
  exceptMany: (n: number) => string;
  without: (names: string[]) => string;
  withoutMany: (n: number) => string;
  withoutMost: (n: number, total: number) => string;
  old: (name: string | null) => string;
  oldMany: (n: number) => string;
  oldAll: string;
  oldDetail: (name: string, days: number) => string;
  oldManyDetail: (stale: number) => string;
  late: (disk: string | null) => string;
  lateMany: (n: number) => string;
  lateDetail: (disk: string, days: number | null) => string;
  see: (n: number) => string;
  ok: string;
  done: (n: number, disk: string, when: string, verified: boolean) => string;
  doneUnknown: (disk: string, when: string) => string;
  act: { log: string; cancel: string; links: string; what: string; backup: (disk: string | null) => string; restore: string; disk: (name: string | null) => string; disks: string; review: string; plan: string; resources: string; open: string };
}

const WORDS: Record<Language, Words> = {
  fr: {
    keepPlugged: (what, disk) => `${what}, laissez ${disk ?? "le disque"} branché.`,
    running: { backup: "Sauvegarde en cours", verify: "Vérification en cours", repair: "Réparation en cours" },
    stopping: "Arrêt en cours",
    ejecting: "Éjection en cours, ne débranchez pas encore.",
    restoring: (machine) => (machine ? `Restauration de ${machine} en cours.` : "Restauration en cours."),
    copied: (done, total) => (done === 0 ? "Aucune machine n’est encore copiée." : done === 1 ? `Une machine sur ${number(total, "fr")} est copiée.` : `${capital(number(done, "fr"))} machines sur ${number(total, "fr")} sont copiées.`),
    checked: (done, total) => (done === 0 ? "Aucune machine n’est encore relue." : done === 1 ? `Une machine sur ${number(total, "fr")} est relue.` : `${capital(number(done, "fr"))} machines sur ${number(total, "fr")} sont relues.`),
    ejectDetail: (disk) => `PBO vous dira quand retirer ${disk}.`,
    restoreDetail: "PBO ne démarre pas la machine à la fin : c’est à vous de le faire.",
    down: { pve: "Proxmox ne répond pas.", pbs: "PBS ne répond pas.", agent: "L’agent de l’hôte ne répond pas." },
    downMany: "Proxmox et l’agent ne répondent pas.",
    cannotKnow: "PBO ne peut pas savoir si tout est à l’abri.",
    lastSuccess: (disk, when) => `La dernière sauvegarde réussie a été faite ${when}, sur ${disk}.`,
    noSuccess: "Aucune sauvegarde n’a encore réussi.",
    failed: "La dernière sauvegarde a échoué.",
    failedDetail: (disk, when) => `C’était ${when}, sur ${disk}.`,
    damaged: (n) => (n === 1 ? "Une copie est abîmée." : `${capital(number(n, "fr"))} copies sont abîmées.`),
    damagedDetail: (n, machine, disk) => (n === 1 ? `${machine ? `Celle de ${machine}, sur ${disk}` : `Elle est sur ${disk}`}. Elle ne peut pas servir à restaurer.` : `${machine ? `Celles de ${machine}, sur ${disk}` : `Elles sont sur ${disk}`}. Elles ne peuvent pas servir à restaurer.`),
    verifyFailed: "Une vérification a échoué.",
    verifyFailedDetail: (disk) => `Les copies de ${disk} ne sont pas sûres.`,
    noAgent: "Il manque l’agent de l’hôte.",
    noAgentDetail: "Sans lui, PBO ne voit pas les disques que vous branchez.",
    noMachine: "PBO ne voit aucune machine.",
    noMachineDetail: "Proxmox répond, mais ne montre ni VM ni conteneur.",
    allIgnored: "Aucune machine n’est suivie.",
    allIgnoredDetail: "Toutes sont ignorées dans les ressources.",
    newDisk: "Un nouveau disque attend votre accord.",
    newDiskDetail: (disk) => `${disk} est branché. PBO n’y écrit rien sans votre accord.`,
    noDisk: "Branchez un premier disque.",
    noDiskDetail: "PBO copie vos machines sur un disque USB, que vous rangez ensuite ailleurs.",
    noCopy: "Aucune sauvegarde pour l’instant.",
    noCopyReady: (disk) => `${disk} est prêt à recevoir la première.`,
    noCopyPlug: "Branchez un disque de sauvegarde pour faire la première.",
    except: (names) => `Tout est à l’abri, sauf ${names.join(" et ")}.`,
    exceptMany: (n) => `Tout est à l’abri, sauf ${number(n, "fr")} machine${n > 1 ? "s" : ""}.`,
    without: (names) => `${names.join(" et ")} ${names.length > 1 ? "n’ont" : "n’a"} aucune copie.`,
    withoutMany: (n) => `${capital(number(n, "fr"))} machine${n > 1 ? "s n’ont" : " n’a"} aucune copie.`,
    withoutMost: (n, total) => `${capital(number(n, "fr"))} machines sur ${number(total, "fr")} n’ont aucune copie.`,
    old: (name) => (name ? `La copie de ${name} est ancienne.` : "La copie d’une machine est ancienne."),
    oldMany: (n) => `Les copies de ${number(n, "fr")} machines sont anciennes.`,
    oldAll: "Toutes les copies sont anciennes.",
    oldDetail: (name, days) => `La dernière copie de ${name} a ${days} jours.`,
    oldManyDetail: (stale) => (stale === 1 ? "Elles ont un jour ou plus." : `Elles ont ${stale} jours ou plus.`),
    late: (disk) => `Tout est à l’abri, mais ${disk ?? "un disque"} est en retard.`,
    lateMany: (n) => `Tout est à l’abri, mais ${number(n, "fr").replace("une", "un")} disques sont en retard.`,
    lateDetail: (disk, days) => (days === null ? `${disk} n’a rien reçu depuis longtemps.` : days === 1 ? `${disk} n’a rien reçu depuis un jour.` : `${disk} n’a rien reçu depuis ${days} jours.`),
    see: (n) => (n === 1 ? "Les copies sont à jour, mais une chose est à voir." : `Les copies sont à jour, mais ${number(n, "fr")} choses sont à voir.`),
    ok: "Tout est à l’abri.",
    done: (n, disk, when, verified) => (n === 1 ? `Une machine a été copiée sur ${disk} ${when}${verified ? ", puis relue sans erreur" : ""}.` : `${capital(number(n, "fr"))} machines ont été copiées sur ${disk} ${when}${verified ? ", puis relues sans erreur" : ""}.`),
    doneUnknown: (disk, when) => `La dernière sauvegarde a réussi ${when}, sur ${disk}.`,
    act: { log: "Voir le journal", cancel: "Annuler", links: "Voir les connexions", what: "Voir ce qui s’est passé", backup: (disk) => (disk ? `Sauvegarder sur ${disk}` : "Sauvegarder maintenant"), restore: "Restaurer une machine", disk: (name) => (name ? `Voir ${name}` : "Voir le disque"), disks: "Voir les disques", review: "Examiner le disque", plan: "Planifier une rotation", resources: "Voir les ressources", open: "Voir" },
  },
  en: {
    keepPlugged: (what, disk) => `${what}, keep ${disk ?? "the disk"} plugged in.`,
    running: { backup: "Backup in progress", verify: "Verification in progress", repair: "Repair in progress" },
    stopping: "Stopping",
    ejecting: "Ejecting, do not unplug yet.",
    restoring: (machine) => (machine ? `Restoring ${machine}.` : "Restore in progress."),
    copied: (done, total) => (done === 0 ? "No machine is copied yet." : `${capital(number(done, "en"))} of ${number(total, "en")} machine${total > 1 ? "s" : ""} ${done === 1 ? "is" : "are"} copied.`),
    checked: (done, total) => (done === 0 ? "No machine is read back yet." : `${capital(number(done, "en"))} of ${number(total, "en")} machine${total > 1 ? "s" : ""} ${done === 1 ? "is" : "are"} read back.`),
    ejectDetail: (disk) => `PBO will tell you when to remove ${disk}.`,
    restoreDetail: "PBO does not start the machine at the end: that is up to you.",
    down: { pve: "Proxmox does not answer.", pbs: "PBS does not answer.", agent: "The host agent does not answer." },
    downMany: "Proxmox and the agent do not answer.",
    cannotKnow: "PBO cannot know whether all is safe.",
    lastSuccess: (disk, when) => `The last successful backup was made ${when}, on ${disk}.`,
    noSuccess: "No backup has succeeded yet.",
    failed: "The last backup failed.",
    failedDetail: (disk, when) => `It was ${when}, to ${disk}.`,
    damaged: (n) => (n === 1 ? "One copy is damaged." : `${capital(number(n, "en"))} copies are damaged.`),
    damagedDetail: (n, machine, disk) => (n === 1 ? `${machine ? `The one of ${machine}, on ${disk}` : `It is on ${disk}`}. It cannot be used to restore.` : `${machine ? `Those of ${machine}, on ${disk}` : `They are on ${disk}`}. They cannot be used to restore.`),
    verifyFailed: "A verification failed.",
    verifyFailedDetail: (disk) => `The copies on ${disk} cannot be trusted.`,
    noAgent: "The host agent is missing.",
    noAgentDetail: "Without it, PBO does not see the disks you plug in.",
    noMachine: "PBO sees no machine.",
    noMachineDetail: "Proxmox answers, but shows no VM and no container.",
    allIgnored: "No machine is watched.",
    allIgnoredDetail: "All of them are ignored in the resources.",
    newDisk: "A new disk is waiting for your approval.",
    newDiskDetail: (disk) => `${disk} is plugged in. PBO writes nothing to it without your approval.`,
    noDisk: "Plug in a first disk.",
    noDiskDetail: "PBO copies your machines to a USB disk, that you then keep elsewhere.",
    noCopy: "No backup yet.",
    noCopyReady: (disk) => `${disk} is ready for the first one.`,
    noCopyPlug: "Plug in a backup disk to make the first one.",
    except: (names) => `All is safe, except ${names.join(" and ")}.`,
    exceptMany: (n) => `All is safe, except ${number(n, "en")} machine${n > 1 ? "s" : ""}.`,
    without: (names) => `${names.join(" and ")} ${names.length > 1 ? "have" : "has"} no copy.`,
    withoutMany: (n) => `${capital(number(n, "en"))} machine${n > 1 ? "s have" : " has"} no copy.`,
    withoutMost: (n, total) => `${capital(number(n, "en"))} of ${number(total, "en")} machines have no copy.`,
    old: (name) => (name ? `The copy of ${name} is old.` : "The copy of one machine is old."),
    oldMany: (n) => `The copies of ${number(n, "en")} machines are old.`,
    oldAll: "Every copy is old.",
    oldDetail: (name, days) => `The last copy of ${name} is ${days} day${days === 1 ? "" : "s"} old.`,
    oldManyDetail: (stale) => (stale === 1 ? "They are one day old or more." : `They are ${stale} days old or more.`),
    late: (disk) => `All is safe, but ${disk ?? "one disk"} is late.`,
    lateMany: (n) => `All is safe, but ${number(n, "en")} disks are late.`,
    lateDetail: (disk, days) => (days === null ? `${disk} has received nothing for a long time.` : `${disk} has received nothing for ${days === 1 ? "one day" : `${days} days`}.`),
    see: (n) => (n === 1 ? "The copies are up to date, but one thing needs a look." : `The copies are up to date, but ${number(n, "en")} things need a look.`),
    ok: "All is safe.",
    done: (n, disk, when, verified) => `${capital(number(n, "en"))} machine${n > 1 ? "s were" : " was"} copied to ${disk} ${when}${verified ? ", then read back without an error" : ""}.`,
    doneUnknown: (disk, when) => `The last backup succeeded ${when}, on ${disk}.`,
    act: { log: "See the log", cancel: "Cancel", links: "See the connections", what: "See what happened", backup: (disk) => (disk ? `Back up to ${disk}` : "Back up now"), restore: "Restore a machine", disk: (name) => (name ? `See ${name}` : "See the disk"), disks: "See the disks", review: "Review the disk", plan: "Plan a rotation", resources: "See the resources", open: "See" },
  },
};

const LATE = "rotation_stale";

/** The first rule that applies, in this order: a task in progress; PBO cannot
 *  know; a failure or a damaged copy; nothing set up or no copy at all; a
 *  machine without a copy, an old copy, a late disk or anything to do; all well. */
export function phrase(data: PhraseData, language: Language): Phrase {
  const w = WORDS[language];
  const { now, ready, lastSuccess } = data;
  const named = (name: string) => (short(name) ? name : null);
  const link = (label: string, href: string): PhraseAction => ({ key: "link", label, href });
  const restore: PhraseAction = { key: "restore", label: w.act.restore };
  const backup: PhraseAction[] = ready ? [{ key: "backup", label: w.act.backup(named(ready.name)), id: ready.id }] : [];
  const when = (iso: string) => day(iso, now, language);
  const success = lastSuccess ? w.lastSuccess(lastSuccess.disk, when(lastSuccess.at)) : w.noSuccess;
  const say = (tone: Tone, title: string, detail: string[], actions: PhraseAction[]): Phrase => ({ tone, title, detail: detail.filter(Boolean).join(" "), actions: actions.slice(0, 2) });

  const { active, links } = data;
  if (active) {
    const disk = named(active.disk);
    const progress = active.total === 0 ? "" : active.kind === "verify" ? w.checked(active.done, active.total) : active.kind === "backup" ? w.copied(active.done, active.total) : "";
    const actions: PhraseAction[] = [{ key: "log", label: w.act.log }, ...(active.cancellable ? [{ key: "cancel" as const, label: w.act.cancel }] : [])];
    if (active.kind === "eject") return say("run", w.ejecting, [w.ejectDetail(active.disk)], actions);
    if (active.kind === "restore") return say("run", w.restoring(active.machine && named(active.machine)), [w.restoreDetail], actions);
    return say("run", w.keepPlugged(active.stopping ? w.stopping : w.running[active.kind], disk), [progress], actions);
  }

  if (!links.pve || links.pbs === false || links.agent === false) {
    const title = !links.pve ? (links.agent === false ? w.downMany : w.down.pve) : links.agent === false ? w.down.agent : w.down.pbs;
    return say("unknown", title, [w.cannotKnow, success], [link(w.act.links, "/integrations")]);
  }

  const { lastFailed } = data;
  if (lastFailed) return say("fail", w.failed, [w.failedDetail(lastFailed.disk, when(lastFailed.at)), success], [{ key: "run", label: w.act.what, id: lastFailed.id }, ...backup]);

  const watched = data.machines.filter((machine) => !machine.ignored);
  const copies = watched.flatMap((machine) => (machine.external_copies ?? []).map((copy) => ({ machine: machine.name, copy })));
  const damaged = copies.filter(({ copy }) => copy.damaged);
  const alert = data.alerts.find((item) => item.code === "damaged_versions");
  if (damaged.length || alert) {
    const n = damaged.reduce((sum, { copy }) => sum + (copy.damaged ?? 0), 0) || Number(alert?.params.count) || 1;
    const disk = damaged[0] ? { id: damaged[0].copy.disk_id, name: damaged[0].copy.disk_name } : { id: alert!.disk_id, name: alert!.disk_name ?? "" };
    // Several machines or disks: the first page to open is named, the sheet says the rest.
    const machine = damaged.length === 1 ? damaged[0].machine : null;
    return say("fail", w.damaged(n), [w.damagedDetail(n, machine, disk.name)], [link(w.act.disk(named(disk.name)), `/disks/${disk.id}`), ...backup]);
  }
  const unsafe = data.alerts.find((item) => item.code === "verify_failed");
  if (unsafe) return say("fail", w.verifyFailed, [w.verifyFailedDetail(unsafe.disk_name ?? "")], [link(w.act.disk(named(unsafe.disk_name ?? "")), `/disks/${unsafe.disk_id}`), ...backup]);

  if (links.agent === undefined) return say("idle", w.noAgent, [w.noAgentDetail], [link(w.act.links, "/integrations")]);
  if (!data.machines.length) return say("idle", w.noMachine, [w.noMachineDetail], [link(w.act.links, "/integrations")]);
  if (!watched.length) return say("idle", w.allIgnored, [w.allIgnoredDetail], [link(w.act.resources, "/assets")]);
  const without = watched.filter((machine) => !(machine.external_copies ?? []).some(isUsable)).map((machine) => machine.name);
  if (without.length === watched.length) {
    if (!data.trustedDisks) {
      return data.newDisk
        ? say("idle", w.newDisk, [w.newDiskDetail(data.newDisk.name)], [link(w.act.review, `/disks?disk=${data.newDisk.id}`)])
        : say("idle", w.noDisk, [w.noDiskDetail], [link(w.act.disks, "/disks")]);
    }
    return say("idle", w.noCopy, [ready ? w.noCopyReady(ready.name) : w.noCopyPlug], [...backup, link(w.act.plan, "/planning")]);
  }

  const done = lastSuccess ? (lastSuccess.machines ? w.done(lastSuccess.machines, lastSuccess.disk, when(lastSuccess.at), lastSuccess.verified) : w.doneUnknown(lastSuccess.disk, when(lastSuccess.at))) : "";
  const ages = watched.flatMap((machine) => {
    const dates = (machine.external_copies ?? []).flatMap((copy) => (isUsable(copy) && copy.newest ? [serverDate(copy.newest).getTime()] : []));
    return dates.length ? [{ name: machine.name, days: daysSince(new Date(Math.max(...dates)), now) }] : [];
  });
  const old = ages.filter((item) => item.days >= data.staleDays);

  if (without.length) {
    const names = without.length <= 2 && without.every(short);
    const most = without.length * 2 > watched.length;
    const title =
      most && without.length > 1
        ? w.withoutMost(without.length, watched.length)
        : old.length || most
          ? names
            ? w.without(without)
            : w.withoutMany(without.length)
          : names
            ? w.except(without)
            : w.exceptMany(without.length);
    return say("warn", title, [done, without.length <= 2 ? w.without(without) : ""], [...backup, restore]);
  }
  if (old.length) {
    const title = old.length === 1 ? w.old(named(old[0].name)) : old.length === watched.length ? w.oldAll : w.oldMany(old.length);
    return say("warn", title, [old.length === 1 ? w.oldDetail(old[0].name, old[0].days) : w.oldManyDetail(data.staleDays), done], backup.length ? [...backup, restore] : [link(w.act.plan, "/planning"), restore]);
  }
  const late = data.alerts.filter((item) => item.code === LATE);
  if (late.length) {
    const [first] = late;
    const days = Number(first.params.days);
    const name = first.disk_name ?? "";
    return say("warn", late.length === 1 ? w.late(named(name)) : w.lateMany(late.length), [w.lateDetail(name, Number.isFinite(days) ? Math.round(days) : null), done], [link(w.act.disk(named(name)), `/disks/${first.disk_id}`), restore]);
  }
  if (data.todo.length) return say("warn", w.see(data.todo.length), [data.todo[0].label], [link(w.act.open, data.todo[0].href), restore]);
  return say("ok", w.ok, [done], [restore, ...backup]);
}
