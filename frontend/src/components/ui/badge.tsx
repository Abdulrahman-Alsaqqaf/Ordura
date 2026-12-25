import { cva, type VariantProps } from "class-variance-authority";
import type { HTMLAttributes } from "react";
import { cn } from "@/lib/cn";

export const badge_variants = cva(
  "inline-flex items-center gap-1.5 whitespace-nowrap rounded-[var(--comp-badge-radius)] border px-2.5 py-0.5 text-xs font-medium leading-tight",
  {
    variants: {
      variant: {
        neutral:
          "border-[var(--color-status-neutral-border)] bg-[var(--color-status-neutral-bg)] text-[var(--color-status-neutral-fg)]",
        brand:
          "border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-brand)]",
        orange:
          "border-[var(--color-border-accent)] bg-[var(--color-bg-accent-subtle)] text-[var(--color-text-accent)]",
        success:
          "border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]",
        warning:
          "border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] text-[var(--color-status-warning-fg)]",
        danger:
          "border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]",
        info: "border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] text-[var(--color-status-info-fg)]",
        accent:
          "border-[var(--color-status-accent-border)] bg-[var(--color-status-accent-bg)] text-[var(--color-status-accent-fg)]",
        carnelian:
          "border-[var(--color-status-carnelian-border)] bg-[var(--color-status-carnelian-bg)] text-[var(--color-status-carnelian-fg)]",
        delivered:
          "border-[var(--color-status-delivered-border)] bg-[var(--color-status-delivered-bg)] text-[var(--color-status-delivered-fg)]",
      },
    },
    defaultVariants: {
      variant: "neutral",
    },
  },
);

export interface BadgeProps
  extends HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badge_variants> {
  /** Renders a subtle matching leading status dot alongside visible label text (never color-only). */
  readonly dot?: boolean;
}

export function Badge({ className, variant, dot = false, children, ...props }: BadgeProps) {
  return (
    <span className={cn(badge_variants({ variant }), className)} {...props}>
      {dot ? (
        <span
          aria-hidden="true"
          className="h-1.5 w-1.5 shrink-0 rounded-full bg-current"
        />
      ) : null}
      {children}
    </span>
  );
}
