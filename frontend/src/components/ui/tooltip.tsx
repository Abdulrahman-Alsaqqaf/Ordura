import {
  cloneElement,
  isValidElement,
  type ReactElement,
  type ReactNode,
  useId,
  useState,
} from "react";
import { cn } from "@/lib/cn";

export type TooltipSide = "top" | "bottom" | "start" | "end";

export interface TooltipProps {
  readonly content: ReactNode;
  readonly children: ReactElement<{
    "aria-describedby"?: string;
    onFocus?: (...args: unknown[]) => void;
    onBlur?: (...args: unknown[]) => void;
    onKeyDown?: (event: React.KeyboardEvent) => void;
  }>;
  readonly side?: TooltipSide;
  readonly disabled?: boolean;
  readonly className?: string;
}

const SIDE_CLASSES: Readonly<Record<TooltipSide, string>> = {
  top: "bottom-full left-1/2 mb-2 -translate-x-1/2",
  bottom: "top-full left-1/2 mt-2 -translate-x-1/2",
  start: "top-1/2 end-full me-2.5 -translate-y-1/2",
  end: "top-1/2 start-full ms-2.5 -translate-y-1/2",
};

/**
 * Lightweight zero-dependency accessible tooltip (`F5.2`).
 * Supports hover + keyboard focus, `Escape` dismissal, logical RTL placement, and
 * `aria-describedby` association.
 */
export function Tooltip({
  content,
  children,
  side = "top",
  disabled = false,
  className,
}: TooltipProps) {
  const tooltipId = useId();
  const [open, setOpen] = useState(false);

  if (disabled || !content || !isValidElement(children)) {
    return children;
  }

  const existingDescribedBy = children.props["aria-describedby"];
  const describedBy = open
    ? [existingDescribedBy, tooltipId].filter(Boolean).join(" ")
    : existingDescribedBy;

  const trigger = cloneElement(children, {
    "aria-describedby": describedBy,
    onFocus: (...args: unknown[]) => {
      setOpen(true);
      children.props.onFocus?.(...args);
    },
    onBlur: (...args: unknown[]) => {
      setOpen(false);
      children.props.onBlur?.(...args);
    },
    onKeyDown: (event: React.KeyboardEvent) => {
      if (event.key === "Escape" && open) {
        setOpen(false);
      }
      children.props.onKeyDown?.(event);
    },
  });

  return (
    <span
      className="relative inline-flex"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      {trigger}
      {open ? (
        <span
          id={tooltipId}
          role="tooltip"
          className={cn(
            "pointer-events-none absolute z-[var(--primitive-z-toast)] whitespace-nowrap rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--color-text-primary)] shadow-[var(--elevation-popover)]",
            SIDE_CLASSES[side],
            className,
          )}
        >
          {content}
        </span>
      ) : null}
    </span>
  );
}
