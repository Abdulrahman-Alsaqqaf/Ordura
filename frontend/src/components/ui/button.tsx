import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { Loader2 } from "lucide-react";
import type { ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/cn";

export const button_variants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-[var(--comp-button-radius)] text-sm font-medium transition-[color,background-color,border-color,box-shadow,transform] duration-[var(--primitive-duration-fast)] ease-[var(--primitive-ease-standard)] motion-safe:active:scale-[0.98] pointer-coarse:min-h-11 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--color-bg-surface)] disabled:pointer-events-none disabled:opacity-50 cursor-pointer",
  {
    variants: {
      variant: {
        primary:
          "bg-[var(--color-action-primary)] text-[var(--color-action-primary-fg)] shadow-[var(--elevation-raised)] hover:bg-[var(--color-action-primary-hover)]",
        accent:
          "bg-[var(--color-action-accent)] text-[var(--color-action-accent-fg)] shadow-[var(--elevation-raised)] hover:bg-[var(--color-action-accent-hover)]",
        secondary:
          "bg-[var(--color-action-secondary)] text-[var(--color-action-secondary-fg)] hover:bg-[var(--color-action-secondary-hover)]",
        outline:
          "border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-primary)] shadow-[var(--elevation-raised)] hover:bg-[var(--color-bg-subtle)] hover:border-[var(--color-border-control)]",
        ghost:
          "bg-transparent text-[var(--color-text-primary)] hover:bg-[var(--color-bg-subtle)]",
        destructive:
          "bg-[var(--color-action-destructive)] text-[var(--color-action-destructive-fg)] shadow-[var(--elevation-raised)] hover:bg-[var(--color-action-destructive-hover)]",
      },
      size: {
        sm: "h-[var(--comp-button-height-sm)] px-3 text-xs",
        md: "h-[var(--comp-button-height-md)] px-4 text-sm",
        lg: "h-[var(--comp-button-height-lg)] px-6 text-base",
        icon: "pointer-coarse:min-w-11 h-[var(--comp-button-height-md)] w-[var(--comp-button-height-md)] p-0",
      },
    },
    defaultVariants: {
      variant: "primary",
      size: "md",
    },
  },
);

export interface ButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof button_variants> {
  readonly asChild?: boolean;
  readonly isLoading?: boolean;
}

export function Button({
  className,
  variant,
  size,
  asChild = false,
  isLoading = false,
  disabled,
  children,
  type = "button",
  ...props
}: ButtonProps) {
  if (asChild) {
    return (
      <Slot
        className={cn(button_variants({ variant, size }), className)}
        aria-busy={isLoading || undefined}
        {...props}
      >
        {children}
      </Slot>
    );
  }

  return (
    <button
      type={type}
      disabled={disabled || isLoading}
      aria-busy={isLoading || undefined}
      className={cn(button_variants({ variant, size }), className)}
      {...props}
    >
      {isLoading ? (
        <Loader2 className="h-4 w-4 shrink-0 animate-spin" aria-hidden="true" />
      ) : null}
      {children}
    </button>
  );
}
