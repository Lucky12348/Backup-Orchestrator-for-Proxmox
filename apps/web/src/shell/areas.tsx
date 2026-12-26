import { createContext, useContext, useEffect, type ReactNode } from "react";
import { createPortal } from "react-dom";

/**
 * Areas a style's shell may give to the pages: a toolbar for the page's title
 * and actions, a panel for the details of the selected item. Without them
 * ("classic") the parts stay where the page writes them.
 */
export interface ShellAreas {
  toolbar: HTMLElement | null;
  panel: HTMLElement | null;
  /** The page has a panel: its area is only shown then. */
  registerPanel: () => () => void;
  /** Something was selected: shows the panel where it is not always visible (phones, closed panel). */
  showPanel: () => void;
}

export const ShellAreasContext = createContext<ShellAreas | null>(null);

export function useShellAreas(): ShellAreas | null {
  return useContext(ShellAreasContext);
}

/** Title and actions of a page. */
export function PageBar({ children, className = "flex flex-wrap items-center gap-3" }: { children: ReactNode; className?: string }) {
  const areas = useContext(ShellAreasContext);
  if (!areas) return <div className={className}>{children}</div>;
  return areas.toolbar ? createPortal(children, areas.toolbar) : null;
}

/** Details of the selected item, next to the page's content. */
export function DetailsPanel({ children, className, label }: { children: ReactNode; className?: string; label?: string }) {
  const areas = useContext(ShellAreasContext);
  const register = areas?.registerPanel;
  useEffect(() => register?.(), [register]);
  if (!areas) {
    return (
      <aside aria-label={label} className={className}>
        {children}
      </aside>
    );
  }
  return areas.panel ? createPortal(children, areas.panel) : null;
}
