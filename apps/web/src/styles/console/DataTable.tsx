import type { ReactNode } from "react";

import { ActionMenuArea, type MenuAction } from "../../ui/ActionMenu";
import { PHONE, useMedia } from "../../ui/useMedia";

export interface Column<T> {
  key: string;
  label: string;
  cell: (row: T) => ReactNode;
  /** The label is for screen readers only (icons, buttons). */
  quiet?: boolean;
  align?: "right";
  /** Where the cell goes on a phone; without it, the cell is only on wide screens. */
  phone?: "icon" | "title" | "detail" | "action";
  /** Another content for the phone. Null: nothing. */
  phoneCell?: (row: T) => ReactNode;
  /** Hidden first when the window gets narrow. */
  wide?: boolean;
}

/** One table for the whole style. On a phone each row becomes a line on two levels. */
export function DataTable<T>({
  label,
  columns,
  rows,
  rowKey,
  tone,
  useMenu,
  name,
}: {
  label: string;
  columns: Column<T>[];
  rows: readonly T[];
  rowKey: (row: T) => string | number;
  tone?: (row: T) => "err" | "current" | undefined;
  /** The menu of a row (right click, long press, Shift+F10). A hook: called once per row. */
  useMenu?: (row: T) => { actions: MenuAction[]; label: string };
  /** data-<name>=<key> on each row, for the tests. */
  name?: string;
}) {
  const phone = useMedia(PHONE);
  const row = (item: T, as: "tr" | "li", children: ReactNode) => {
    const key = rowKey(item);
    const attributes = { "data-row-tone": tone?.(item), "data-row": name ? `${name}:${key}` : undefined };
    if (!useMenu) return as === "tr" ? <tr key={key} {...attributes}>{children}</tr> : <li key={key} {...attributes}>{children}</li>;
    return (
      <MenuRow key={key} as={as} item={item} useMenu={useMenu} attributes={attributes}>
        {children}
      </MenuRow>
    );
  };
  if (phone) {
    const cells = (item: T, place: Column<T>["phone"]) =>
      columns
        .filter((column) => column.phone === place)
        .map((column) => ({ key: column.key, content: (column.phoneCell ?? column.cell)(item) }))
        .filter(({ content }) => content !== null && content !== undefined && content !== "" && content !== false);
    return (
      <ul className="cs-rows" aria-label={label}>
        {rows.map((item) =>
          row(
            item,
            "li",
            <>
              {cells(item, "icon").map(({ key, content }) => <span key={key} className="cs-row-icon">{content}</span>)}
              <span className="cs-row-text">
                <span className="cs-row-title">{cells(item, "title").map(({ key, content }) => <span key={key}>{content}</span>)}</span>
                <span className="cs-row-detail">{cells(item, "detail").map(({ key, content }) => <span key={key}>{content}</span>)}</span>
              </span>
              {cells(item, "action").map(({ key, content }) => <span key={key} className="cs-row-action">{content}</span>)}
            </>,
          ),
        )}
      </ul>
    );
  }
  return (
    <div className="cs-table-scroll">
      <table className="cs-table" aria-label={label}>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key} scope="col" data-col={column.key} data-align={column.align} data-wide={column.wide ? "" : undefined}>
                {column.quiet ? <span className="sr-only">{column.label}</span> : column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((item) =>
            row(
              item,
              "tr",
              columns.map((column) => (
                <td key={column.key} data-col={column.key} data-align={column.align} data-wide={column.wide ? "" : undefined}>
                  {column.cell(item)}
                </td>
              )),
            ),
          )}
        </tbody>
      </table>
    </div>
  );
}

function MenuRow<T>({ as, item, useMenu, attributes, children }: { as: "tr" | "li"; item: T; useMenu: (row: T) => { actions: MenuAction[]; label: string }; attributes: Record<string, unknown>; children: ReactNode }) {
  const { actions, label } = useMenu(item);
  return (
    <ActionMenuArea as={as} tabIndex={-1} actions={actions} label={label} {...attributes}>
      {children}
    </ActionMenuArea>
  );
}
