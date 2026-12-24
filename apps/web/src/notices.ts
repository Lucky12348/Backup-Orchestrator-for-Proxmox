// B26: what the legacy global banners said ("External backup run started",
// errors of an action…) is now a toast. useAppData queues notices, the shell
// turns each one into a toast (NoticeToasts). Pure module (node:test).

export type NoticeTone = "success" | "danger" | "info";

export interface Notice {
  id: number;
  tone: NoticeTone;
  /** Untranslated text (API message, legacy French/English strings). */
  message: string;
  /** Stable API code (readiness, disk decision, rescan…) translated by the UI. */
  code?: string;
  /** Values of the code's sentence (`detail.params`). */
  params?: Record<string, unknown>;
}

/** Error raised by api.ts: HTTP status + the API `detail.code` when there is one. */
export class ApiError extends Error {
  status: number;
  code?: string;
  /** The API's whole `detail` object (e.g. `run_id` of planning_run_active). */
  details?: Record<string, unknown>;
  constructor(message: string, status: number, code?: string, details?: Record<string, unknown>) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

/** B60: codes api.ts gives itself, translated in `t.apiErrors`. */
export const NETWORK_ERROR = "network";
export const SESSION_EXPIRED = "session_expired";
/** The API failed without saying why ("Internal Server Error"). */
export const SERVER_ERROR = "server_error";

/** PBO did not answer: already said by the one connection toast. */
export function isNetworkError(error: unknown): boolean {
  return error instanceof ApiError && error.code === NETWORK_ERROR;
}

type ErrorTexts = { error: string; apiErrors: Record<string, string> };

/** The text of a failed request: its code's translation (`table` first), else the API message. */
export function errorText(error: unknown, t: ErrorTexts, table: Record<string, string> = {}): string {
  const code = (error as { code?: string } | null)?.code;
  const known = code ? (table[code] ?? t.apiErrors[code]) : undefined;
  return known ?? (error instanceof Error ? error.message : t.error);
}

let nextId = 0;

export function makeNotice(tone: NoticeTone, message: string, code?: string): Notice {
  nextId += 1;
  return { id: nextId, tone, message, code };
}

export function noticeFromError(error: unknown): Notice {
  if (error instanceof ApiError) return { ...makeNotice("danger", error.message, error.code), params: error.details?.params as Notice["params"] };
  return error instanceof Error ? makeNotice("danger", error.message) : makeNotice("danger", "Unknown error", "unknown");
}

/** Translated title of a notice: the code's text when the UI knows it. */
export function noticeTitle(notice: Notice, tables: Array<Record<string, string> | undefined>): string {
  if (notice.code) {
    for (const table of tables) {
      const text = table?.[notice.code];
      if (text) return text;
    }
  }
  return notice.message;
}
