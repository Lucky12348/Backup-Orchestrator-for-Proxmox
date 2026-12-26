import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Loader2, RefreshCw } from "lucide-react";

import { Button } from "../../components/ui/button";
import { CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "../../components/ui/card";
import { Progress } from "../../components/ui/progress";
import { wizardApi, type SetupCheck } from "../api";
import { checkProblem, checkReady } from "../logic";
import { CommandBlock, ErrorAlert, TaskLine, TechnicalNote, useText } from "../shared";

/** Everything PBO needs in this mode, read now. A failed line stops the setup here. */
export function ChecksStep({ onBack, onFinish }: { onBack: () => void; onFinish: () => void }) {
  const text = useText();
  const [checks, setChecks] = useState<SetupCheck[] | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const started = useRef(false);

  const run = useCallback(async () => {
    setRunning(true);
    setError(null);
    try {
      setChecks(await wizardApi.checks());
    } catch (err) {
      setChecks(null);
      setError(err);
    } finally {
      setRunning(false);
    }
  }, []);

  useEffect(() => {
    if (started.current) return; // StrictMode double effect
    started.current = true;
    void run();
  }, [run]);

  return (
    <>
      <CardHeader>
        <CardTitle>{text.checks.title}</CardTitle>
        <CardDescription>{text.checks.description}</CardDescription>
      </CardHeader>
      <CardContent>
        {running ? (
          <p className="flex items-center gap-2 text-sm text-muted" role="status">
            <Loader2 className="h-4 w-4 animate-spin" />
            {text.checks.running}
          </p>
        ) : checks ? (
          <CheckList checks={checks} />
        ) : null}
        <ErrorAlert error={error} />
        <Button variant="secondary" className="self-start" onClick={() => void run()} disabled={running}>
          <RefreshCw />
          {text.checks.again}
        </Button>
      </CardContent>
      <CardFooter>
        <Button variant="ghost" onClick={onBack}>
          <ArrowLeft />
          {text.back}
        </Button>
        <Button onClick={onFinish} disabled={running || !checkReady(checks)}>
          {text.checks.finish}
          <ArrowRight />
        </Button>
      </CardFooter>
    </>
  );
}

export function CheckList({ checks }: { checks: SetupCheck[] }) {
  const text = useText();
  const labels = text.checks.labels as Record<string, string>;
  const failed = checks.filter((check) => check.status === "failed").length;
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm font-medium">{failed ? text.checks.failed(failed) : text.checks.ready}</p>
      <Progress value={(checks.filter((check) => check.status === "ok").length / checks.length) * 100} />
      <ul className="flex flex-col gap-2 text-sm">
        {checks.map((check) => (
          <TaskLine key={check.key} label={labels[check.key] ?? check.key} state={check.status === "skipped" ? "pending" : check.status}>
            {check.code ? (
              <div className="flex min-w-0 flex-col gap-2 pb-2 pl-[26px] text-[13px] text-muted">
                <p>{checkProblem(check, text.checks.problems)}</p>
                {(["host", "pbs"] as const).map((where) => {
                  const lines = check.commands.filter((item) => item.where === where).map((item) => item.command);
                  return lines.length ? (
                    <div key={where} className="flex flex-col gap-1.5">
                      <p>{where === "host" ? text.checks.onHost : text.checks.onPbs}</p>
                      <CommandBlock lines={lines} />
                    </div>
                  ) : null;
                })}
                <TechnicalNote detail={typeof check.params.detail === "string" ? check.params.detail : ""} />
              </div>
            ) : null}
          </TaskLine>
        ))}
      </ul>
    </div>
  );
}
