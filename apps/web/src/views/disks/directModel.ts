// BACKUP_MODE=direct (Phase 8.3): a disk kept on the Proxmox host — its state,
// the steps of an operation, what the disk holds, coded errors, the recovery
// key. Pure module (node:test), no React.

import type { DirectContentItem, DirectDiskInfo, DirectIssue, DirectOperation } from "../../types.ts";
import type { Tone } from "./diskModel.ts";

export type DirectState = DirectDiskInfo["state"];
/** What the card and the panel show: the state, or the operation in progress. */
export type DirectView = DirectState | "busy";

interface DirectDiskLike {
  connected: boolean;
  trusted: boolean;
  reject_reason?: string | null;
  direct_disk?: DirectDiskInfo | null;
}

export const DIRECT_TONE: Record<DirectView, Tone> = { unprepared: "warn", ready: "ok", locked: "off", mounted: "ok", busy: "run" };

/** The operation to show: a cleaning after a removal is PBO's own business. */
export function shownOperation(disk: DirectDiskLike): DirectOperation | null {
  const operation = disk.direct_disk?.operation ?? null;
  return operation && operation.kind !== "clean" ? operation : null;
}

export function directState(disk: DirectDiskLike): DirectState {
  return disk.direct_disk?.state ?? "unprepared";
}

/** Null when the common status says it better (new, ejected, unplugged, rejected…). */
export function directView(disk: DirectDiskLike, status: string): DirectView | null {
  if (shownOperation(disk)?.status === "running" && status !== "unplugged" && status !== "pulled") return "busy";
  return status === "approved" ? directState(disk) : null;
}

export type DirectAction = "prepare" | "mount" | "prepareAgain" | "recoveryKey";

/** What can be asked of a plugged disk (eject and the rest: diskActions). */
export function directActions(disk: DirectDiskLike, status: string): DirectAction[] {
  if (status === "new") return ["prepare"];
  if (status !== "approved") return [];
  const state = directState(disk);
  if (state === "unprepared") return ["prepare"];
  const actions: DirectAction[] = state === "mounted" ? [] : ["mount", "prepareAgain"];
  return disk.direct_disk?.encrypted ? [...actions, "recoveryKey"] : actions;
}

/** Ordered steps of what the dialogs follow (codes: apps/agent direct_disk.py,
 *  services/direct_disks.py). An eject has its own run. */
const STEPS: Partial<Record<DirectOperation["kind"], string[]>> = {
  prepare: ["check", "wipe", "partition", "encrypt", "recovery_key", "format", "unlock", "mount", "verify", "storage"],
  mount: ["check", "unlock", "mount", "verify", "storage"],
  recovery_key: ["check", "recovery_key"],
};
const ENCRYPTED_ONLY = new Set(["encrypt", "recovery_key", "unlock"]);

export interface DirectStep {
  key: string;
  state: "done" | "active" | "failed" | "upcoming";
}

/** `encrypted`: whether this operation encrypts, known by the caller. `reached`: the furthest step seen. */
export function operationSteps(operation: DirectOperation, encrypted: boolean, reached: number): { steps: DirectStep[]; index: number } {
  const keys = (STEPS[operation.kind] ?? []).filter((key) => encrypted || !ENCRYPTED_ONLY.has(key));
  // The mount that follows a preparation starts with its own checks: never go back.
  const found = keys.indexOf(operation.step);
  const index = Math.max(found, reached, 0);
  const steps = keys.map((key, at): DirectStep => {
    if (operation.status === "done" || at < index) return { key, state: "done" };
    if (at > index) return { key, state: "upcoming" };
    return { key, state: operation.status === "failed" ? "failed" : "active" };
  });
  return { steps, index };
}

/** The operation the dialog follows: the disk's own, once it is the one just asked. */
export function followedOperation(live: DirectOperation | null, asked: DirectOperation | null): DirectOperation | null {
  if (!asked) return null;
  return live && live.kind === asked.kind && live.started_at >= asked.started_at ? live : asked;
}

type Params = Record<string, unknown>;

/** Values of an error, readable: users of the disk, VM or containers, lists. */
export function issueValues(params: Params, lang: "fr" | "en"): Record<string, string> {
  const one = (value: unknown): string => {
    if (Array.isArray(value)) return value.map(one).filter(Boolean).join(", ");
    if (value && typeof value === "object") {
      const item = value as { name?: unknown; pid?: unknown; type?: unknown; vmid?: unknown };
      if (item.vmid !== undefined) return `${item.type === "ct" || item.type === "lxc" ? "CT" : "VM"} ${String(item.vmid)}`;
      return `${String(item.name ?? "")}${item.pid ? ` (${String(item.pid)})` : ""}`;
    }
    if (typeof value === "number") return lang === "fr" ? String(value).replace(".", ",") : String(value);
    return value === null || value === undefined ? "" : String(value);
  };
  return Object.fromEntries(Object.entries(params).map(([key, value]) => [key, one(value)]));
}

/** A coded refusal or failure in the UI language (the server's English if the code is unknown). */
export function directMessage(issue: DirectIssue, texts: Record<string, string>, lang: "fr" | "en"): string {
  const template = texts[issue.code];
  if (!template) return issue.message;
  const values = issueValues(issue.params ?? {}, lang);
  return template.replace(/\{(\w+)\}/g, (_, key: string) => values[key] || "?");
}

/** A failed request ({code, details.params} of ApiError) as an issue; null = no code. */
export function issueOf(error: unknown): DirectIssue | null {
  const failure = error as { code?: string; message?: string; details?: { params?: Params } } | null;
  return failure?.code ? { code: failure.code, message: failure.message ?? failure.code, params: failure.details?.params ?? {} } : null;
}

export function contentName(item: DirectContentItem): string {
  return [item.part ? `#${item.part}` : null, item.type, item.label ? `"${item.label}"` : null].filter(Boolean).join(" · ");
}

// --- Recovery key -----------------------------------------------------------------
/** Crockford base32: no I, L, O, U. Same format as RECOVERY_KEY in services/direct_disks.py. */
const ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";
export const RECOVERY_KEY_FORMAT = /^[0-9A-HJKMNP-TV-Z]{5}(?:-[0-9A-HJKMNP-TV-Z]{5}){7}$/;

/** 200 random bits as 8 groups of 5 characters. Made in the browser, shown once. */
export function newRecoveryKey(fill: (bytes: Uint8Array) => Uint8Array = (bytes) => crypto.getRandomValues(bytes)): string {
  const characters = [...fill(new Uint8Array(40))].map((byte) => ALPHABET[byte % 32]); // 256 = 8 × 32: no bias
  return Array.from({ length: 8 }, (_, group) => characters.slice(group * 5, group * 5 + 5).join("")).join("-");
}

export function recoveryFileName(serial: string): string {
  return `pbo-recovery-key-${serial.replace(/[^A-Za-z0-9._-]+/g, "_")}.txt`;
}

export function recoveryFile(template: string, values: { name: string; serial: string; key: string; date: string }): string {
  return template.replace(/\{(name|serial|key|date)\}/g, (_, field: keyof typeof values) => values[field]);
}
