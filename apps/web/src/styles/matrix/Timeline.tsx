import { useEffect, useRef, useState, type CSSProperties } from "react";
import { Link, useNavigate } from "react-router-dom";

import { getAgenda } from "../../api";
import type { Language, TranslationDictionary } from "../../i18n";
import { openRunModal } from "../../runs/openRun";
import { useRunMenu } from "../../runs/runMenu";
import type { ExternalBackupRun } from "../../types";
import { useContextMenu } from "../../ui/ActionMenu";
import { useReconnect } from "../../useConnection";
import type { NextRotation } from "../../views/dashboard/dashboardModel";
import { useDisk } from "../../views/disks/DiskTag";
import { runKind } from "../../views/disks/diskModel";
import { diskColor } from "../../views/disks/diskProfile";
import { fill, formatTime, formatWhen, serverDate } from "../../views/format";
import type { AgendaItem } from "../../views/planning/calendarModel";
import { daysSince } from "../../views/resources/matrixModel";
import { PAST_DAYS, timeline, type Mark } from "./model";
import { matrixText } from "./text";

const locale = (language: Language) => (language === "fr" ? "fr-FR" : "en-GB");
const DAY = 24 * 3600 * 1000;

/** Backups done and to come, on one line. */
export function Timeline({ runs, rotation, now, language, t }: { runs: ExternalBackupRun[]; rotation: NextRotation | null; now: Date; language: Language; t: TranslationDictionary }) {
  const text = matrixText(t);
  const [items, setItems] = useState<AgendaItem[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const scroller = useRef<HTMLDivElement | null>(null);
  const changed = runs.map((run) => `${run.id}${run.status}`).join();
  const today = now.toDateString();
  useEffect(() => {
    let cancelled = false;
    getAgenda(new Date(now.getTime() - PAST_DAYS * DAY), new Date(now.getTime() + 62 * DAY), false).then(
      (agenda) => {
        if (cancelled) return;
        setItems(agenda.items);
        setFailed(false);
      },
      () => !cancelled && setFailed(true),
    );
    return () => {
      cancelled = true;
    };
    // `now` changes every minute: once a day is enough.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [changed, rotation?.at, today, attempt]);
  useReconnect(() => setAttempt((value) => value + 1));

  // Verifications and repairs are not backups.
  const backups = (items ?? []).filter((item) => {
    const run = runs.find((other) => other.id === item.backup_run_id);
    return item.kind !== "proxmox" && item.status !== "running" && (!run || runKind(run) === "backup");
  });
  const { marks, now: line } = timeline(backups, now);
  // Phones: the line is wider than the screen; it opens on the present.
  useEffect(() => {
    const box = scroller.current;
    if (box) box.scrollLeft = box.scrollWidth;
  }, [items]);
  const failure = [...marks].reverse().find((mark) => mark.item.status === "failed" && mark.item.backup_run_id);
  const missed = [...marks].reverse().find((mark) => mark.kind === "missed");
  const next = rotation
    ? fill(text.next, {
        day: new Intl.DateTimeFormat(locale(language), daysSince(now, new Date(rotation.at)) < 7 ? { weekday: "long" } : { day: "numeric", month: "long" }).format(new Date(rotation.at)),
        time: formatTime(rotation.at, language),
        disk: rotation.diskLabel,
      })
    : text.noNext;

  return (
    <section className="mx-timeline" aria-labelledby="mx-timeline">
      <header>
        <h2 id="mx-timeline">{next}</h2>
        {rotation ? null : (
          <Link to="/planning" className="mx-link">
            {text.plan}
          </Link>
        )}
        {failure ? (
          <span className="mx-failure">
            {fill(text.failure, { date: dayOf(failure.item.starts_at, language), disk: failure.item.disk_label ?? "" })}{" "}
            <button type="button" className="mx-link" onClick={() => openRunModal(failure.item.backup_run_id!)}>
              {text.see}
            </button>
          </span>
        ) : null}
        {missed ? (
          <span className="mx-failure">
            {fill(text.missed, { date: dayOf(missed.item.starts_at, language), disk: missed.item.disk_label ?? "" })}{" "}
            <Link to="/planning" className="mx-link">
              {text.see}
            </Link>
          </span>
        ) : null}
      </header>
      {failed && !items ? (
        <p className="mx-note" data-tone="err">
          {text.timelineFailed}
        </p>
      ) : items && !marks.length ? (
        <p className="mx-note">{fill(text.noPast, { n: PAST_DAYS })}</p>
      ) : (
        <div className="mx-line-scroll" ref={scroller}>
          <ol className="mx-line" aria-label={text.timeline}>
            {marks.map((mark) => (
              <MarkItem key={mark.item.id} mark={mark} run={runs.find((run) => run.id === mark.item.backup_run_id)} now={now} language={language} t={t} />
            ))}
            {items ? (
              <li className="mx-now" style={{ "--at": `${line}%` } as CSSProperties}>
                <span className="sr-only">{text.now}</span>
              </li>
            ) : null}
          </ol>
        </div>
      )}
    </section>
  );
}

function dayOf(iso: string, language: Language): string {
  return new Intl.DateTimeFormat(locale(language), { day: "numeric", month: "short" }).format(serverDate(iso));
}

function MarkItem({ mark: { item, at, kind, label }, run, now, language, t }: { mark: Mark<AgendaItem>; run?: ExternalBackupRun; now: Date; language: Language; t: TranslationDictionary }) {
  const text = matrixText(t);
  const navigate = useNavigate();
  const disk = useDisk({ serial: item.disk_serial });
  const name = item.disk_label ?? disk?.display_name ?? "";
  const menu = useContextMenu(useRunMenu(run, t, language), fill(t.menu.label, { name }));
  const what = fill(text.mark, { date: formatWhen(item.starts_at, language, now, t.dashboardV2), disk: name, status: t.planningV2.status[item.status].toLowerCase() });
  return (
    <li className="mx-mark" data-kind={kind} data-status={item.status} style={{ "--at": `${at}%` } as CSSProperties}>
      <button type="button" {...(run ? menu.props : {})} title={what} aria-label={what} data-disk-color={diskColor(disk?.color) ?? "none"} onClick={() => (item.backup_run_id ? openRunModal(item.backup_run_id) : navigate("/planning"))}>
        <span />
      </button>
      {label ? <span aria-hidden>{dayOf(item.starts_at, language)}</span> : null}
      {menu.panel}
    </li>
  );
}
