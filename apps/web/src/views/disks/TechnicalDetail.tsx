import type { TranslationDictionary } from "../../i18n";
import type { DirectIssue } from "../../types";

/** What the host said about a failure (systemd, cryptsetup…), as is, folded. */
export function TechnicalDetail({ params, t }: { params: DirectIssue["params"]; t: TranslationDictionary }) {
  const detail = params?.detail;
  if (typeof detail !== "string" || !detail) return null;
  return (
    <details className="min-w-0" data-technical>
      <summary className="cursor-pointer text-xs font-medium">{t.direct.technicalDetail}</summary>
      <pre className="m-0 mt-1.5 max-h-56 overflow-auto whitespace-pre-wrap font-mono text-xs leading-[1.5] [overflow-wrap:anywhere]">{detail}</pre>
    </details>
  );
}
