import { createContext, useContext, useId, type InputHTMLAttributes, type ReactNode } from "react";
import { CheckCircle2, ChevronRight, Circle, Loader2, XCircle } from "lucide-react";

import { Alert } from "../components/ui/alert";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "../components/ui/collapsible";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { cn } from "../components/ui/utils";
import { WizardError } from "./api";
import type { WizardText } from "./i18n";

export const TextContext = createContext<WizardText | null>(null);

export function useText(): WizardText {
  const text = useContext(TextContext);
  if (!text) throw new Error("useText outside the wizard");
  return text;
}

/**
 * The API returns {code, message}: the code is translated here (stable), the
 * message is the English technical detail, only shown in a collapsed
 * "Details" block so the alert itself stays in the UI language.
 */
export function ErrorAlert({ error }: { error: unknown }) {
  const text = useText();
  if (!error) return null;
  const wizardError = error instanceof WizardError ? error : null;
  const code = wizardError?.code ?? (error as { code?: string })?.code ?? "generic";
  const known = (text.errors as Record<string, string>)[code];
  const detail = error instanceof Error ? error.message : "";
  return (
    <Alert variant={code === "pbs_too_old" ? "warning" : "danger"} title={known ?? text.errors.generic}>
      {detail ? <TechnicalNote detail={detail} /> : null}
    </Alert>
  );
}

/** The raw text of the failure, in English, folded. */
export function TechnicalNote({ detail }: { detail: string }) {
  const text = useText();
  if (!detail) return null;
  return (
    <Collapsible>
      <CollapsibleTrigger className="group flex items-center gap-1 text-[13px] text-muted hover:text-fg">
        <ChevronRight className="h-3.5 w-3.5 transition-transform group-data-[state=open]:rotate-90" />
        {text.details}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <p lang="en" className="mt-1.5 whitespace-pre-wrap break-words font-mono text-[12px] text-faint">
          {detail}
        </p>
      </CollapsibleContent>
    </Collapsible>
  );
}

export type TaskState = "pending" | "running" | "ok" | "failed";

/** One line of a list of checks or tasks; `children` = what to do about it. */
export function TaskLine({ label, state, children }: { label: string; state: TaskState; children?: ReactNode }) {
  const icon =
    state === "ok" ? (
      <CheckCircle2 className="h-4 w-4 text-success" />
    ) : state === "failed" ? (
      <XCircle className="h-4 w-4 text-danger" />
    ) : state === "running" ? (
      <Loader2 className="h-4 w-4 animate-spin text-accent" />
    ) : (
      <Circle className="h-4 w-4 text-faint" />
    );
  return (
    <li className="flex flex-col gap-1.5" data-state={state}>
      <span className="flex items-center gap-2.5">
        {icon}
        <span className={state === "pending" ? "text-faint" : "text-fg"}>{label}</span>
      </span>
      {children}
    </li>
  );
}

/**
 * Commands to run on a host: a selectable block, deliberately WITHOUT a copy
 * button (writing shell commands to the clipboard is flagged as "ClickFix"
 * by uBlock Origin). One click selects the whole block.
 */
export function CommandBlock({ lines, className }: { lines: string[]; className?: string }) {
  return (
    <pre
      className={cn(
        "select-all overflow-x-auto whitespace-pre-wrap break-all rounded-lg border border-border bg-bg px-4 py-3 font-mono text-[13px] leading-relaxed text-fg",
        className,
      )}
      style={{ userSelect: "all" }}
    >
      {lines.join("\n")}
    </pre>
  );
}

export function Fingerprint({ value }: { value: string }) {
  return (
    <code className="block break-all rounded-lg border border-border bg-bg px-3 py-2 font-mono text-[12.5px] leading-relaxed text-fg">
      {value}
    </code>
  );
}

interface FieldProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string;
  hint?: ReactNode;
}

export function Field({ label, hint, className, ...props }: FieldProps) {
  const id = useId();
  return (
    <div className={cn("flex flex-col gap-1.5", className)}>
      <Label htmlFor={id}>{label}</Label>
      <Input id={id} {...props} />
      {hint ? <p className="text-[13px] text-faint">{hint}</p> : null}
    </div>
  );
}

export function SummaryList({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="divide-y divide-border rounded-lg border border-border">
      {rows.map(([label, value]) => (
        <div key={label} className="flex items-start justify-between gap-4 px-4 py-2.5 text-sm">
          <dt className="text-muted">{label}</dt>
          <dd className="min-w-0 break-words text-right font-medium text-fg">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function ManualSection({ children, title }: { children: ReactNode; title: string }) {
  return (
    <Collapsible className="rounded-lg border border-dashed border-border">
      <CollapsibleTrigger className="group flex w-full items-center gap-2 px-4 py-3 text-sm text-muted hover:text-fg">
        <ChevronRight className="h-4 w-4 transition-transform group-data-[state=open]:rotate-90" />
        {title}
      </CollapsibleTrigger>
      <CollapsibleContent className="flex flex-col gap-4 px-4 pb-4">{children}</CollapsibleContent>
    </Collapsible>
  );
}
