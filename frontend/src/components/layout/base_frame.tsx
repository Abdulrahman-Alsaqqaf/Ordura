import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

export interface BaseFrameProps {
  readonly header?: ReactNode;
  readonly footer?: ReactNode;
  readonly children: ReactNode;
  readonly className?: string;
}

export function BaseFrame({ header, footer, children, className }: BaseFrameProps) {
  return (
    <div className={cn("flex min-h-screen flex-col bg-[var(--color-bg-canvas)]", className)}>
      {header ? (
        <header className="sticky top-0 z-[var(--primitive-z-sticky)] border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)]/95 backdrop-blur-sm">
          <div className="mx-auto flex min-h-[var(--comp-layout-header-height)] w-full max-w-[var(--comp-layout-max-width)] items-center justify-between gap-4 px-4 py-3 sm:px-6">
            {header}
          </div>
        </header>
      ) : null}

      <main className="mx-auto w-full max-w-[var(--comp-layout-max-width)] flex-1 px-4 py-6 sm:px-6 sm:py-8">
        {children}
      </main>

      {footer ? (
        <footer className="border-t border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)]">
          <div className="mx-auto w-full max-w-[var(--comp-layout-max-width)] px-4 py-4 text-xs text-[var(--color-text-muted)] sm:px-6">
            {footer}
          </div>
        </footer>
      ) : null}
    </div>
  );
}
