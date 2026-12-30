import { Store } from "lucide-react";
import { useState } from "react";
import { cn } from "@/lib/cn";

export interface RestaurantLogoBadgeProps {
  /** Restaurant display name used to generate a crisp Arabic/Latin monogram fallback. */
  readonly name?: string | null;
  /** Optional future remote/local brand logo image URL. Falls back gracefully on error. */
  readonly logoUrl?: string | null;
  readonly size?: "sm" | "md" | "lg";
  readonly className?: string;
}

const SIZE_CLASSES: Readonly<Record<NonNullable<RestaurantLogoBadgeProps["size"]>, string>> = {
  sm: "h-7 w-7 text-[11px] rounded-[var(--primitive-radius-md)]",
  md: "h-9 w-9 text-xs rounded-[var(--primitive-radius-lg)]",
  lg: "h-11 w-11 text-sm rounded-[var(--primitive-radius-xl)]",
};

function extract_monogram(name?: string | null): string {
  const cleaned = (name ?? "").trim();
  if (!cleaned) {
    return "";
  }
  // Skip common Arabic prefix words "مطعم" / "مطاعم" and definite article "الـ"
  const words = cleaned.split(/\s+/).filter(Boolean);
  const meaningful =
    words.length > 1 && (words[0] === "مطعم" || words[0] === "مطاعم")
      ? words.slice(1)
      : words;
  const first = meaningful[0] ?? words[0] ?? "";
  const withoutAl =
    first.length > 2 && first.startsWith("ال") ? first.slice(2) : first;
  return withoutAl.slice(0, 1);
}

/**
 * Refined tenant restaurant logo emblem shown beside the restaurant name across
 * Sidebar & Topbar. Supports an optional future `logoUrl` image with graceful
 * monogram/Store icon fallback styled in ORDURA's Emerald palette.
 */
export function RestaurantLogoBadge({
  name,
  logoUrl,
  size = "md",
  className,
}: RestaurantLogoBadgeProps) {
  const [imgFailed, setImgFailed] = useState(false);
  const initial = extract_monogram(name);

  if (logoUrl && !imgFailed) {
    return (
      <span
        className={cn(
          "inline-flex shrink-0 items-center justify-center overflow-hidden border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] shadow-[var(--elevation-raised)]",
          SIZE_CLASSES[size],
          className,
        )}
      >
        <img
          src={logoUrl}
          alt={name ? `شعار ${name}` : "شعار المطعم"}
          onError={() => setImgFailed(true)}
          className="h-full w-full object-cover"
        />
      </span>
    );
  }

  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-flex shrink-0 items-center justify-center border border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)] font-bold text-[var(--color-text-brand)] shadow-[var(--elevation-raised)]",
        SIZE_CLASSES[size],
        className,
      )}
    >
      {initial ? initial : <Store className={size === "sm" ? "h-3.5 w-3.5" : "h-4 w-4"} />}
    </span>
  );
}
