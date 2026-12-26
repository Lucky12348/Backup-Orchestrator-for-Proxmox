import type { ExternalDisk } from "../../types";
import { diskColor } from "../../views/disks/diskProfile";
import type { Mark } from "./consoleModel";

const SHAPE: Record<Mark, JSX.Element> = {
  ok: (
    <>
      <circle cx="8" cy="8" r="7" fill="var(--cs-ok)" />
      <path d="M4.6 8.2l2.3 2.3 4.5-4.8" fill="none" stroke="var(--cs-on-mark)" strokeWidth="1.7" />
    </>
  ),
  // An octagon, a triangle: red and orange never share a shape.
  err: (
    <>
      <path d="M5.1 1h5.8L15 5.1v5.8L10.9 15H5.1L1 10.9V5.1z" fill="var(--cs-err)" />
      <path d="M5.4 5.4l5.2 5.2M10.6 5.4l-5.2 5.2" stroke="var(--cs-on-mark)" strokeWidth="1.7" />
    </>
  ),
  warn: (
    <>
      <path d="M8 1l7.4 13.4H.6z" fill="var(--cs-warn)" />
      <path d="M8 5.6v4.2M8 11.3v1.6" stroke="var(--cs-on-mark)" strokeWidth="1.6" />
    </>
  ),
  run: (
    <>
      <circle cx="8" cy="8" r="7" fill="var(--cs-run)" />
      <path d="M6.2 4.8l5 3.2-5 3.2z" fill="var(--cs-on-mark)" />
    </>
  ),
  wait: <circle cx="8" cy="8" r="6" fill="none" stroke="var(--cs-wait)" strokeWidth="1.5" />,
  off: (
    <>
      <circle cx="8" cy="8" r="6" fill="none" stroke="var(--cs-wait)" strokeWidth="1.5" />
      <path d="M4.8 8h6.4" stroke="var(--cs-wait)" strokeWidth="1.5" />
    </>
  ),
};

/** A state: its shape says it as much as its colour, `label` says it to a screen reader. */
export function MarkIcon({ mark, label }: { mark: Mark; label?: string }) {
  return (
    <svg className="cs-mark" viewBox="0 0 16 16" role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true} data-mark={mark}>
      {label ? <title>{label}</title> : null}
      {SHAPE[mark]}
    </svg>
  );
}

/** A disk, in its colour; pale when it is not plugged in (the text next to it says it too). */
export function DiskIcon({ disk, plugged = true }: { disk?: Pick<ExternalDisk, "color">; plugged?: boolean }) {
  return (
    <svg className="cs-mark" viewBox="0 0 16 16" aria-hidden data-disk-color={diskColor(disk?.color) ?? "none"} data-away={plugged ? undefined : ""}>
      <rect x="3" y="1.5" width="10" height="13" rx="1.2" fill="var(--disk)" />
      <rect x="5" y="11.6" width="4" height="1.3" fill="var(--cs-on-mark)" opacity=".85" />
    </svg>
  );
}
