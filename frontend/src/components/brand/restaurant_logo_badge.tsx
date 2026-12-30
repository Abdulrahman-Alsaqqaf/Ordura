import { Store } from "lucide-react";
import { useState } from "react";
import { cn } from "@/lib/cn";
import { restaurant_logo_url } from "@/lib/restaurant_media";

export interface RestaurantLogoBadgeProps {
  /** Restaurant display name used to generate a crisp Arabic/Latin monogram fallback. */
  readonly name?: string | null;
  /** Overrides the logo known for this restaurant name. Falls back to a letter on error. */
  readonly logoUrl?: string | null;
  readonly size?: "sm" | "md" | "lg";
  readonly className?: string;
}

const SIZE_CLASSES: Readonly<Record<NonNullable<RestaurantLogoBadgeProps["size"]>, string>> = {
  sm: "h-7 w-7 text-[11px] rounded-[var(--primitive-radius-md)]",
  md: "h-9 w-9 text-xs rounded-[var(--primitive-radius-md)]",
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
 * Sidebar & Topbar, with a letter or Store icon where the logo is not known.
 */
export function RestaurantLogoBadge({
  name,
  logoUrl,
  size = "md",
  className,
}: RestaurantLogoBadgeProps) {
  const [imgFailed, setImgFailed] = useState(false);
  const initial = extract_monogram(name);
  const src = logoUrl ?? restaurant_logo_url(name);

  if (src && !imgFailed) {
    return (
      <span
        className={cn(
          "inline-flex shrink-0 items-center justify-center overflow-hidden border border-[var(--color-border-default)] bg-white",
          SIZE_CLASSES[size],
          className,
        )}
      >
        <img
          src={src}
          alt={name ? `شعار ${name}` : "شعار المطعم"}
          onError={() => setImgFailed(true)}
          className="h-full w-full object-contain"
        />
      </span>
    );
  }

  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-flex shrink-0 items-center justify-center bg-[var(--primitive-orange-300)] font-bold text-[var(--primitive-navy-950)]",
        SIZE_CLASSES[size],
        className,
      )}
    >
      {initial ? initial : <Store className={size === "sm" ? "h-3.5 w-3.5" : "h-4 w-4"} />}
    </span>
  );
}
