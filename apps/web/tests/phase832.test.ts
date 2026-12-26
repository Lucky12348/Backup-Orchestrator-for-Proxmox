// Phase 8.3.2: the wizard of a direct install never mentions PBS, a 500 is
// explained instead of shown raw, and the French texts have their accents.
import assert from "node:assert/strict";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test, { before, type TestContext } from "node:test";

import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { translations } from "../src/i18n.ts";
import { rejectReasonText } from "../src/liveDisks.ts";
import { errorText, noticeTitle } from "../src/notices.ts";
import * as wizardI18n from "../src/setup/i18n.ts";
import { parseApiError, visibleSteps } from "../src/setup/logic.ts";

const LANGS = ["en", "fr"] as const;
const wizardText = (lang: "en" | "fr", direct: boolean) => wizardI18n.wizardText(lang, direct);

/** Every text of a dictionary with its path; functions are called with sample values. */
function texts(value: unknown, path = ""): [string, string][] {
  if (typeof value === "string") return [[path, value]];
  if (typeof value === "function") return [[path, String(value(1, 2))]];
  return Object.entries(value as object).flatMap(([key, child]) => texts(child, path ? `${path}.${key}` : key));
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
let ui: Record<string, any>;

before(async () => {
  const outfile = join(import.meta.dirname, ".build", "phase832.mjs");
  await build({
    stdin: {
      contents: [
        'export { AuthProvider } from "./src/AuthContext";',
        'export { getOverview, uploadDiskPhoto } from "./src/api";',
        'export { TextContext, ErrorAlert } from "./src/setup/shared";',
        'export { Stepper } from "./src/setup/SetupWizard";',
        'export { AdminStep } from "./src/setup/steps/AdminStep";',
        'export { AgentStep } from "./src/setup/steps/AgentStep";',
        'export { PveStep } from "./src/setup/steps/PveStep";',
        'export { NotificationsStep } from "./src/setup/steps/NotificationsStep";',
        'export { DoneStep } from "./src/setup/steps/DoneStep";',
        'export { DiskCardView } from "./src/setup/steps/LiveDisks";',
        'export { ChannelForm } from "./src/views/notifications/ChannelForm";',
        'export { emptyDraft } from "./src/views/notifications/notificationsModel";',
        'export { ToastProvider } from "./src/ui/toast";',
        'export { noticeFromError } from "./src/notices";',
        'export { MemoryRouter } from "react-router-dom";',
      ].join("\n"),
      resolveDir: join(import.meta.dirname, ".."),
      loader: "tsx",
    },
    bundle: true,
    format: "esm",
    platform: "node",
    packages: "external",
    jsx: "automatic",
    outfile,
    logLevel: "silent",
  });
  ui = await import(pathToFileURL(outfile).href);
});

// --- Wizard, direct mode --------------------------------------------------------------
const ABOUT_PBS = /PBS|Proxmox Backup Server|datastore/i;
// Texts of the PBS step, of the lines only shown in PBS mode (rendered below), and
// of the step that offers both modes (Phase 8.6).
const PBS_ONLY = /^(pbs\.|mode\.|steps\.pbs$|checks\.(onPbs$|labels\.pbs|problems\.pbs_)|manual\.(introPbs|datastore)$|done\.(pbs|datastore|syncPbs)$|errors\.(pbs_\w+|bad_credentials|password_required|unknown_datastore|fingerprint_not_confirmed)$)/;

test("direct mode: no text of the wizard is about PBS, in both languages", () => {
  for (const lang of LANGS) {
    const about = texts(wizardText(lang, true)).filter(([path, value]) => !PBS_ONLY.test(path) && ABOUT_PBS.test(value));
    assert.deepEqual(about, [], lang);
    assert.deepEqual(wizardText(lang, false), wizardI18n.WIZARD_TEXT[lang], "PBS mode: unchanged");
  }
  assert.match(wizardText("fr", true).agent.description, /prépare, monte et éjecte le disque USB/);
  assert.match(wizardText("fr", true).agent.description, /accès à l'API/);
  assert.match(wizardText("en", true).agent.description, /prepares, mounts and ejects the USB disk/);
  assert.match(wizardText("fr", false).agent.description, /VM PBS/);
});

test("direct mode: what each step shows is not about PBS either", () => {
  const noop = () => undefined;
  const event = { key: "run_failed", group: "runs", level: "error", default: true };
  for (const lang of LANGS) {
    const text = wizardText(lang, true);
    const catalog = { events: [event], kinds: [], groups: ["runs"] };
    const card = { id: 1, revision: 1, title: "WD", serial: "S", capacityGb: 14, minSizeGb: 32, status: "rejected", rejectReason: "too_small", unplugged: false };
    const pve = { node: "pve", api_url: "https://pve:8006", fingerprint: "AA", token_id: "pbo@pve!pbo", vm_count: 3, ct_count: 1 };
    const steps = {
      stepper: createElement(ui.Stepper, { steps: visibleSteps(true, true, true), current: "admin", labels: text.steps, ariaLabel: text.stepsLabel }),
      admin: createElement(ui.AdminStep),
      agent: createElement(ui.AgentStep, { onNext: noop }),
      pve: createElement(ui.PveStep, { saved: pve, onSaved: noop, onBack: noop, onNext: noop }),
      notifications: createElement(ui.NotificationsStep, { language: lang, onBack: noop, onNext: noop }),
      channel: createElement(ui.ChannelForm, { draft: ui.emptyDraft("ntfy", ["run_failed"]), onChange: noop, catalog, t: translations[lang], serverErrors: {}, compact: true }),
      done: createElement(ui.DoneStep, { progress: { backup_mode: "direct", current_step: "done", completed: true, data: { pve } }, language: lang, onFinish: noop }),
      rejected: createElement(ui.DiskCardView, { card, language: lang, direct: true, onExamine: noop }),
    };
    for (const [name, step] of Object.entries(steps)) {
      const markup = renderToStaticMarkup(
        createElement(
          ui.MemoryRouter,
          null,
          createElement(ui.ToastProvider, { closeLabel: "x", viewLabel: "v" }, createElement(ui.AuthProvider, null, createElement(ui.TextContext.Provider, { value: text }, step))),
        ) as never,
      );
      assert.ok(markup.length > 50, `${lang} ${name} is rendered`);
      assert.doesNotMatch(markup, ABOUT_PBS, `${lang} ${name}`);
    }
  }
  assert.match(rejectReasonText("too_small", 32, "fr"), /datastore PBS/, "PBS mode: unchanged");
});

// --- Server errors ----------------------------------------------------------------------
test("a 500 is explained, with what to do, instead of « Internal Server Error »", async (t: TestContext) => {
  const answers = [
    new Response("Internal Server Error", { status: 500, headers: { "content-type": "text/plain; charset=utf-8" } }),
    new Response("Internal Server Error", { status: 500, headers: { "content-type": "text/plain; charset=utf-8" } }),
    new Response('{"detail":"The disk photo cannot be stored."}', { status: 500, headers: { "content-type": "application/json" } }),
  ];
  t.mock.method(globalThis, "fetch", async () => answers.shift());
  const failure = (call: Promise<unknown>) => call.then(() => assert.fail("refused"), (error: unknown) => error);

  const raw = await failure(ui.getOverview());
  for (const lang of LANGS) {
    const dictionary = translations[lang];
    for (const shown of [errorText(raw, dictionary), noticeTitle(ui.noticeFromError(raw), [dictionary.apiErrors])]) {
      assert.doesNotMatch(shown, /Internal Server Error/);
      assert.match(shown, lang === "fr" ? /Réessayez.*journalctl -u pbo\.service/ : /Try again.*journalctl -u pbo\.service/);
    }
  }
  const upload = await failure(ui.uploadDiskPhoto(1, new Blob(["x"])));
  assert.doesNotMatch(errorText(upload, translations.fr), /Internal Server Error/);
  // A server that says what went wrong is still quoted.
  assert.equal(errorText(await failure(ui.getOverview()), translations.fr), "The disk photo cannot be stored.");
});

test("the wizard explains a 500 too; a reverse proxy in PBO's place is PBO not answering", () => {
  assert.equal(parseApiError(500, "Internal Server Error").code, "server_error");
  assert.equal(parseApiError(502, "<html>Bad gateway</html>").code, "network");
  assert.deepEqual(parseApiError(502, '{"detail":{"code":"agent_failed","message":"x"}}'), { code: "agent_failed", message: "x" });
  for (const lang of LANGS) {
    assert.match(wizardText(lang, true).errors.server_error, /journalctl -u pbo\.service/);
  }
});

// --- French ------------------------------------------------------------------------------
// Words whose spelling without an accent is always a mistake in these texts.
const NO_ACCENT =
  /(?<![\p{L}])(donnees?|echecs?|echoue\p{L}*|termine[es]{1,2}|reessay\p{L}*|rafraichir|dernieres?|activites?|recentes?|etat|hotes?|modeles?|executions?|desactive\p{L}*|connecte[es]*|deconnecte\p{L}*|degrade[es]*|succes|enregistree?s?|supprimes|detecte\p{L}*|deja|apres|reseau|systemes?|numero|verifi(?:e|ez|er|cation)|cree[es]*|dedie[es]*|planifie[es]+|selection\p{L}*|precedente?s?|ejecter|ejection|evenements?|parametres?|memoire|echeance|frequence|execute[es]*)(?![\p{L}])/iu;

test("French texts have their accents", () => {
  assert.match("Reessayer", NO_ACCENT);
  assert.match("Impossible de charger les donnees", NO_ACCENT);
  assert.doesNotMatch("Réessayer les données", NO_ACCENT);
  const faulty = [...texts(translations.fr), ...texts(wizardText("fr", false)), ...texts(wizardText("fr", true))].filter(([, value]) => NO_ACCENT.test(value));
  assert.deepEqual(faulty, []);
  assert.equal(translations.fr.error, "Impossible de charger les données du tableau de bord.");
  assert.equal(translations.fr.retry, "Réessayer");
});
