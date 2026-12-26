import type { TranslationDictionary } from "../../i18n";
import { languageOf } from "../../i18nDirect";

/** Words only the "phrase" style needs; the sentences are in phraseModel.ts, the rest in src/i18n.ts. */
const TEXT = {
  en: {
    next: "What comes next",
    past: "What happened",
    plug: "Plug in {disk} before {time}",
    planned: "Backup on {disk} at {time}",
    disabledRotation: "No rotation planned",
    nothingNext: "Nothing is waiting for you.",
    move: "Schedule",
    open: "Open",
    today: "Today",
    yesterday: "Yesterday",
    todo: "To do",
    late: "Late",
    run: { backup: "{disk}", eject: "Eject {disk}", verify: "Verification of {disk}", repair: "Repair of {disk}", restore: "Restore from {disk}" },
    failed: "Failed: {what}",
    cancelled: "Cancelled: {what}",
    machine: "1 machine",
    machines: "{n} machines",
    allRuns: "All the activity",
    waiting: { one: "1 machine waiting", many: "{n} machines waiting" },
    search: "Search",
    down: "Connections to check",
  },
  fr: {
    next: "La suite",
    past: "Ce qui s’est passé",
    plug: "Branchez {disk} avant {time}",
    planned: "Sauvegarde sur {disk} à {time}",
    disabledRotation: "Aucune rotation planifiée",
    nothingNext: "Rien ne vous attend.",
    move: "Planning",
    open: "Ouvrir",
    today: "Aujourd’hui",
    yesterday: "Hier",
    todo: "À faire",
    late: "En retard",
    run: { backup: "{disk}", eject: "Éjection de {disk}", verify: "Vérification de {disk}", repair: "Réparation de {disk}", restore: "Restauration depuis {disk}" },
    failed: "Échec : {what}",
    cancelled: "Annulée : {what}",
    machine: "1 machine",
    machines: "{n} machines",
    allRuns: "Toute l’activité",
    waiting: { one: "1 machine en attente", many: "{n} machines en attente" },
    search: "Rechercher",
    down: "Connexions à vérifier",
  },
};

export type PhraseText = (typeof TEXT)["en"];

export function phraseText(t: TranslationDictionary): PhraseText {
  return TEXT[languageOf(t)];
}

export { TEXT as PHRASE_TEXT };
