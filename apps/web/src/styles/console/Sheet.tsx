import type { ReactNode } from "react";

/** The facts of a machine or a disk, on the right of its page. Empty lines are left out. */
export function Sheet({ title, rows }: { title: string; rows: { key: string; label: string; value: ReactNode }[] }) {
  return (
    <section className="cs-sheet" aria-label={title}>
      <h2>{title}</h2>
      <dl>
        {rows
          .filter((row) => row.value !== null && row.value !== undefined && row.value !== "")
          .map((row) => (
            <div key={row.key} data-fact={row.key}>
              <dt>{row.label}</dt>
              <dd>{row.value}</dd>
            </div>
          ))}
      </dl>
    </section>
  );
}
