import { cn } from "@/lib/cn";

export interface PartnerMonogramProps {
  /** Stable partner source code (e.g. `mock_partner_a`, `jahez`). */
  readonly code: string;
  /** Optional accessible display name; defaults to decorative when paired with visible text. */
  readonly name?: string;
  readonly size?: "sm" | "md" | "lg";
  readonly decorative?: boolean;
  readonly className?: string;
}

const partnerLogos = new Map([
  ["mock_partner_a", "/brand/partner_a.svg"],
  ["mock_partner_b", "/brand/partner_b.svg"],
  ["partner_a", "/brand/partner_a.svg"],
  ["luqma", "/brand/partner_b.svg"],
  ["wassali", "/brand/partner_a.svg"],
  ["partner_b", "/brand/partner_b.svg"],
]);

const MONOGRAM_TONES: readonly string[] = [
  "border-[var(--color-border-brand)] bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-brand)]",
  "border-[var(--color-status-info-border)] bg-[var(--color-status-info-bg)] text-[var(--color-status-info-fg)]",
  "border-[var(--color-border-accent)] bg-[var(--color-bg-accent-subtle)] text-[var(--color-text-accent)]",
  "border-[var(--color-status-accent-border)] bg-[var(--color-status-accent-bg)] text-[var(--color-status-accent-fg)]",
  "border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]",
  "border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] text-[var(--color-status-warning-fg)]",
];

const SIZE_CLASSES: Readonly<Record<NonNullable<PartnerMonogramProps["size"]>, string>> = {
  sm: "h-7 w-7 rounded-[var(--primitive-radius-sm)] text-xs",
  md: "h-9 w-9 rounded-[var(--primitive-radius-md)] text-xs",
  lg: "h-11 w-11 rounded-[var(--primitive-radius-md)] text-sm",
};

function derive_monogram_chars(code: string): string {
  const cleaned = code.trim().toLowerCase();
  if (!cleaned) {
    return "DP";
  }
  const rawParts = cleaned.split(/[-_\s]+/).filter(Boolean);
  const parts =
    rawParts.length > 1 && rawParts[0] === "mock" ? rawParts.slice(1) : rawParts;

  if (parts.length >= 2) {
    const first = parts[0]?.[0] ?? "";
    const second = parts[1]?.[0] ?? "";
    const pair = `${first}${second}`.toUpperCase();
    if (pair.length > 0) {
      return pair;
    }
  }
  return cleaned.replace(/[^a-z0-9]/g, "").slice(0, 2).toUpperCase() || "DP";
}

function hash_tone_index(code: string): number {
  const normalized = code.trim().toLowerCase();
  let hash = 0;
  for (let i = 0; i < normalized.length; i += 1) {
    hash = (hash * 31 + normalized.charCodeAt(i)) >>> 0;
  }
  return hash % MONOGRAM_TONES.length;
}

/**
 * Deterministic token-driven monogram badge for delivery partners (`F5.6 Wave 1`).
 * Uses strictly existing ORDURA semantic tokens (Light & Dark WCAG AA safe; zero raw hex/rgb)
 * and renders strictly as a visual scan aid paired with visible partner names.
 */
export function PartnerMonogram({
  code,
  name,
  size = "md",
  decorative = true,
  className,
}: PartnerMonogramProps) {
  const logo = partnerLogos.get(code.trim().toLowerCase());
  if (logo) {
    return (
      <img
        src={logo}
        alt={decorative ? "" : name ?? code}
        className={cn("shrink-0", SIZE_CLASSES[size], className)}
      />
    );
  }

  const chars = derive_monogram_chars(code);
  const toneClass = MONOGRAM_TONES[hash_tone_index(code)] ?? MONOGRAM_TONES[0]!;

  return (
    <span
      aria-hidden={decorative || undefined}
      aria-label={!decorative ? name ?? code : undefined}
      role={!decorative ? "img" : undefined}
      className={cn(
        "ltr-isolate inline-flex shrink-0 items-center justify-center border font-mono font-semibold tracking-tight select-none",
        SIZE_CLASSES[size],
        toneClass,
        className,
      )}
    >
      {chars}
    </span>
  );
}
