import type { Language } from "../../i18n";
import { dayInSentence, fill, formatTime, serverDate } from "../../views/format";
import type { ConsoleText } from "./text";

/** Days from now in the local calendar: 0 today, 1 yesterday, -1 tomorrow. */
function daysFromNow(iso: string, now: Date): number {
  const day = (value: Date) => Date.UTC(value.getFullYear(), value.getMonth(), value.getDate());
  return Math.round((day(now) - day(serverDate(iso))) / 86_400_000);
}

const utc = (iso: string) => serverDate(iso).toISOString();

/** "dimanche 27 déc. à 21:00", "aujourd’hui à 05:01", "demain, dimanche 27 déc. à 21:00". */
export function whenAt(iso: string, language: Language, now: Date, text: ConsoleText): string {
  const days = daysFromNow(iso, now);
  const day = days === 0 ? text.day.today : days === 1 ? text.day.yesterday : days === -1 ? `${text.day.tomorrow}, ${dayOf(iso, language, now)}` : dayOf(iso, language, now);
  return fill(text.at, { day, time: formatTime(iso, language) });
}

/** In a column of dates: "24 déc. à 05:01", "Aujourd’hui à 05:01". */
export function stamp(iso: string, language: Language, now: Date, text: ConsoleText): string {
  const days = daysFromNow(iso, now);
  return capital(days === 0 || days === 1 ? whenAt(iso, language, now, text) : fill(text.at, { day: shortDay(iso, language, now), time: formatTime(iso, language) }));
}

/** "24 déc.", without the day of the week. */
export function shortDay(iso: string, language: Language, now: Date): string {
  return dayOf(iso, language, now).replace(/^\S+ /, "");
}

/** "jeudi 24 déc., il y a 2 jours"; "aujourd’hui à 05:01". The year once it matters. */
export function whenAgo(iso: string, language: Language, now: Date, text: ConsoleText): string {
  const days = daysFromNow(iso, now);
  if (days < 2) return whenAt(iso, language, now, text);
  return `${dayOf(iso, language, now)}, ${fill(text.ago.many, { n: days })}`;
}

export function dayOf(iso: string, language: Language, now: Date): string {
  const year = serverDate(iso).getFullYear();
  return `${dayInSentence(utc(iso), language)}${year === now.getFullYear() ? "" : ` ${year}`}`;
}

export function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function counted(texts: { one: string; many: string }, n: number, values: Record<string, string | number> = {}): string {
  return fill(n === 1 ? texts.one : texts.many, { n, ...values });
}
