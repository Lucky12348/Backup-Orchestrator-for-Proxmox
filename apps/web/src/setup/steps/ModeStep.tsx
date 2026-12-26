import { useState } from "react";
import { ArrowRight, Loader2 } from "lucide-react";

import type { BackupMode } from "../../backupMode";
import { Alert } from "../../components/ui/alert";
import { Button } from "../../components/ui/button";
import { CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "../../components/ui/card";
import { RadioCard, RadioGroup } from "../../components/ui/radio-group";
import { wizardApi, type SetupProgress } from "../api";
import { ErrorAlert, useText } from "../shared";

const MODES: BackupMode[] = ["direct", "pbs"];

/**
 * With or without PBS (Phase 8.6). Nothing is selected unless the operator
 * already chose, or the installation asked for a mode (PBO_BACKUP_MODE). The
 * server decides what is still allowed.
 */
export function ModeStep({ progress, onChosen }: { progress: SetupProgress; onChosen: (progress: SetupProgress) => void }) {
  const text = useText();
  const current = progress.backup_mode ?? null;
  const locked = Boolean(progress.mode_locked);
  const [mode, setMode] = useState<BackupMode | null>(current ?? progress.preselected_mode ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const submit = async () => {
    if (!mode) return;
    setBusy(true);
    setError(null);
    try {
      onChosen(await wizardApi.chooseMode(mode));
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <>
      <CardHeader>
        <CardTitle>{text.mode.title}</CardTitle>
        <CardDescription>{text.mode.description}</CardDescription>
      </CardHeader>
      <CardContent>
        <RadioGroup value={mode ?? ""} onValueChange={(value) => setMode(value as BackupMode)} disabled={busy || locked} aria-label={text.mode.title}>
          {MODES.map((value) => (
            <RadioCard key={value} value={value} className="items-start disabled:opacity-60 [&>span:first-child]:mt-0.5">
              <span className="flex min-w-0 flex-1 flex-col gap-1.5">
                <span className="text-sm font-medium">{text.mode[value].title}</span>
                {text.mode[value].lines.map((line) => (
                  <span key={line} className="text-[13px] text-muted">
                    {line}
                  </span>
                ))}
              </span>
            </RadioCard>
          ))}
        </RadioGroup>
        <p className="text-[13px] text-muted">{locked ? text.mode.locked : text.mode.final}</p>
        {current === "pbs" && mode === "direct" ? <Alert variant="warning" title={text.mode.forgetsPbs} /> : null}
        <ErrorAlert error={error} />
      </CardContent>
      <CardFooter className="justify-end">
        <Button onClick={() => void submit()} disabled={!mode || busy}>
          {busy ? <Loader2 className="animate-spin" /> : null}
          {text.continue}
          <ArrowRight />
        </Button>
      </CardFooter>
    </>
  );
}
