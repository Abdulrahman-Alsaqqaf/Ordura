import { NavLink } from "react-router-dom";
import { ActiveMarker } from "@/components/layout/active_marker";
import { cn } from "@/lib/cn";

export interface SectionTabsProps {
  readonly label: string;
  readonly tabs: ReadonlyArray<{ readonly to: string; readonly labelAr: string }>;
}

/** Links between sibling pages, with an underline that slides to the open one. */
export function SectionTabs({ label, tabs }: SectionTabsProps) {
  return (
    <nav aria-label={label} className="relative flex items-center gap-1 border-b border-[var(--color-border-default)]">
      {tabs.map((tab) => (
        <NavLink
          key={tab.to}
          to={tab.to}
          end
          className={({ isActive }) =>
            cn(
              "px-3.5 py-2 text-sm transition-colors",
              isActive
                ? "font-semibold text-[var(--color-text-brand)]"
                : "font-medium text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]",
            )
          }
        >
          {tab.labelAr}
        </NavLink>
      ))}
      <ActiveMarker id={label} edge="bottom" className="bg-[var(--color-action-primary)]" />
    </nav>
  );
}
