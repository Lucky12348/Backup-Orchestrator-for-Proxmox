import { useState } from "react";

import type { Language, TranslationDictionary } from "../../i18n";
import { LogLines } from "../../runs/LiveRunModal";
import { filterEntries, isRunning, type JournalEntry, type LogFilter } from "../../runs/runModel";
import { useRunMonitor } from "../../runs/RunMonitor";
import { downloadJournal } from "../../runs/runTitle";
import { consoleText } from "./text";

/** The log of the task PBO follows: in the panel at the bottom, or in its page on a phone. */
export function RunLog({ t, language }: { t: TranslationDictionary; language: Language }) {
  const monitor = useRunMonitor();
  const [filter, setFilter] = useState<LogFilter>("all");
  const run = monitor.activeRun;
  const entries = filterEntries((monitor.journal?.entries ?? []) as JournalEntry[], filter);
  return (
    <div className="cs-log">
      <div className="cs-log-tools">
        {(["all", "warn", "err"] as const).map((key) => (
          <button key={key} type="button" className="cs-tab" aria-pressed={filter === key} onClick={() => setFilter(key)}>{t.runModal.filters[key]}</button>
        ))}
        <span className="cs-space" />
        {run ? <button type="button" className="cs-link" onClick={() => downloadJournal(run, monitor.journal, t)}>{consoleText(t).run.logDownload}</button> : null}
      </div>
      <LogLines entries={entries} templates={t.runLog as Record<string, string>} empty={t.runModal.emptyLog} lang={language} follow={isRunning(run)} resumeLabel={t.runModal.resumeFollow} />
    </div>
  );
}
