import { cva, type VariantProps } from "class-variance-authority";
import type { HTMLAttributes } from "react";
import { cn } from "@/lib/cn";

export const badge_variants = cva(
  "inline-flex items-center gap-1.5 whitespace-nowrap rounded-[var(--comp-badge-radius)] px-1.5 py-0.5 text-xs font-medium leading-snug",
  {
    variants: {
      variant: {
        neutral: "bg-[var(--color-status-neutral-bg)] text-[var(--color-status-neutral-fg)]",
        brand: "bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-brand)]",
        orange: "bg-[var(--color-bg-accent-subtle)] text-[var(--color-text-accent)]",
        success: "bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]",
        warning: "bg-[var(--color-status-warning-bg)] text-[var(--color-status-warning-fg)]",
        danger: "bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]",
        info: "bg-[var(--color-status-info-bg)] text-[var(--color-status-info-fg)]",
        accent: "bg-[var(--color-status-accent-bg)] text-[var(--color-status-accent-fg)]",
        carnelian: "bg-[var(--color-status-carnelian-bg)] text-[var(--color-status-carnelian-fg)]",
        delivered: "bg-[var(--color-status-delivered-bg)] text-[var(--color-status-delivered-fg)]",
      },
    },
    defaultVariants: {
      variant: "neutral",
    },
  },
);

type BadgeVariant = NonNullable<VariantProps<typeof badge_variants>["variant"]>;

const MARK_COLORS: Readonly<Record<BadgeVariant, string>> = {
  neutral: "bg-[var(--color-border-control)]",
  brand: "bg-[var(--color-action-primary)]",
  orange: "bg-[var(--ordura-accent-500)]",
  success: "bg-[var(--color-status-success-fg)]",
  warning: "bg-[var(--primitive-amber-500)]",
  danger: "bg-[var(--color-status-danger-fg)]",
  info: "bg-[var(--color-status-info-fg)]",
  accent: "bg-[var(--color-status-accent-fg)]",
  carnelian: "bg-[var(--ordura-accent-500)]",
  delivered: "bg-[var(--color-status-delivered-bg)]",
};

export interface BadgeProps
  extends HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badge_variants> {
  /**
   * For a state that repeats down a list: plain text beside a coloured mark, without a filled
   * label, so a column of states reads as text and the odd one stands out.
   */
  readonly dot?: boolean;
}

export function Badge({ className, variant, dot = false, children, ...props }: BadgeProps) {
  if (dot) {
    return (
      <span
        className={cn(
          "inline-flex items-center gap-1.5 whitespace-nowrap text-xs font-medium leading-snug text-[var(--color-text-primary)]",
          className,
        )}
        {...props}
      >
        <span
          aria-hidden="true"
          className={cn("size-2 shrink-0 rounded-[2px]", MARK_COLORS[variant ?? "neutral"])}
        />
        {children}
      </span>
    );
  }
  return (
    <span className={cn(badge_variants({ variant }), className)} {...props}>
      {children}
    </span>
  );
}
