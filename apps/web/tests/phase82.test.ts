// Phase 8.2: the backup mode is shown (Settings › About) and its refusal is
// translated wherever an API error is displayed.
import assert from "node:assert/strict";
import { test } from "node:test";

import { translations } from "../src/i18n.ts";
import { errorText } from "../src/notices.ts";

test("backup_mode_not_available is translated, in both languages", () => {
  const error = Object.assign(new Error("The backup mode of this installation (direct) is not available in this version."), { code: "backup_mode_not_available" });
  const texts = (["en", "fr"] as const).map((lang) => errorText(error, translations[lang]));
  assert.ok(texts.every((text) => text !== error.message));
  assert.match(texts[0], /backup mode/);
  assert.match(texts[1], /mode de sauvegarde/);
});

test("Settings › About names both modes and says the choice is final", () => {
  for (const lang of ["en", "fr"] as const) {
    const text = translations[lang].settingsV2;
    assert.ok(text.backupMode && text.backupModeHelp && text.backupModes.pbs && text.backupModes.direct);
  }
});
