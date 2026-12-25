import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/cn";

const avatar_variants = cva(
  "inline-flex shrink-0 items-center justify-center rounded-full border font-semibold select-none",
  {
    variants: {
      size: {
        sm: "h-8 w-8 text-xs",
        md: "h-9 w-9 text-sm",
        lg: "h-11 w-11 text-base",
      },
      tone: {
        brand:
          "border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-brand)]",
        navy:
          "border-[var(--color-border-default)] bg-[var(--color-bg-subtle)] text-[var(--color-text-primary)]",
        orange:
          "border-[var(--color-border-accent)] bg-[var(--color-bg-accent-subtle)] text-[var(--color-text-accent)]",
      },
    },
    defaultVariants: {
      size: "md",
      tone: "brand",
    },
  },
);

export interface AvatarProps extends VariantProps<typeof avatar_variants> {
  readonly name?: string | null;
  readonly decorative?: boolean;
  readonly className?: string;
}

export function get_avatar_initials(name: string | null | undefined): string {
  const cleaned = name?.trim() ?? "";
  if (!cleaned) {
    return "؟";
  }
  const parts = cleaned.split(/\s+/).filter(Boolean);
  if (parts.length === 1) {
    return Array.from(parts[0]!)[0] ?? "؟";
  }
  const first = Array.from(parts[0]!)[0] ?? "";
  const second = Array.from(parts[1]!)[0] ?? "";
  // Avoid mashing Arabic cursive initials together; add hair space for clarity when non-Latin
  const isLatin = /^[A-Za-z0-9]/.test(first) && /^[A-Za-z0-9]/.test(second);
  return isLatin ? `${first}${second}`.toUpperCase() : first;
}

/**
 * Initials avatar supporting Arabic & Latin names cleanly (`F5.2`).
 */
export function Avatar({
  name,
  size,
  tone,
  decorative = true,
  className,
}: AvatarProps) {
  const initials = get_avatar_initials(name);
  return (
    <span
      className={cn(avatar_variants({ size, tone }), className)}
      {...(decorative
        ? { "aria-hidden": true }
        : { role: "img", "aria-label": name?.trim() || "مستخدم" })}
    >
      {initials}
    </span>
  );
}
