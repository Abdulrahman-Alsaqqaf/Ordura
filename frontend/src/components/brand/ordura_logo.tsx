import { useId } from "react";
import { cn } from "@/lib/cn";

export type OrduraLogoVariant = "mark" | "app-mark" | "wordmark" | "full";
export type OrduraLogoTone = "auto" | "light" | "dark" | "mono-dark" | "mono-light";
export type OrduraLogoSize = "sm" | "md" | "lg" | "xl";
export type OrduraLogoProduct = "brand" | "restaurant" | "cashier" | "admin";

export interface OrduraLogoProps {
  readonly variant?: OrduraLogoVariant;
  readonly tone?: OrduraLogoTone;
  readonly size?: OrduraLogoSize;
  readonly product?: OrduraLogoProduct;
  readonly label?: string;
  readonly tagline?: string;
  readonly showTagline?: boolean;
  readonly decorative?: boolean;
  readonly className?: string;
}

/**
 * Exact official ORDURA logo mark vector paths (`viewBox="0 0 100 76"`),
 * traced directly from `ORDURA Modern Brand System.png`:
 * - Geometric slanted `O` (top & bottom arches with clean negative-space cutouts)
 * - Three aerodynamic speed lines on the left side
 * - Ascending curved Orange (`Accent 500`) arrow sweeping through the `O`
 */
export const ORDURA_MARK_PATHS = {
  topArch:
    "M27.2 26.2 C28.8 11.4 37.8 0.5 52.8 0.5 H78.4 C91.8 0.5 99.6 8.8 98.8 22.0 C94.6 24.4 89.8 25.8 84.8 26.4 C85.3 18.6 81.6 14.3 74.2 14.3 H53.6 C46.4 14.3 43.2 18.5 42.1 26.2 Z",
  speedLine1:
    "M41.3 29.8 L40.7 35.1 C29.5 35.0 19.5 34.1 12.6 33.1 C12.1 33.0 12.1 32.3 12.6 32.1 C19.8 30.8 29.8 29.9 41.3 29.8 Z",
  speedLine2:
    "M40.2 38.8 L39.5 44.3 C26.0 44.2 13.8 43.3 5.2 42.3 C4.6 42.2 4.6 41.5 5.2 41.3 C14.0 39.9 26.4 39.0 40.2 38.8 Z",
  speedLine3:
    "M35.2 48.0 C31.0 50.1 27.6 52.6 25.2 55.2 C16.0 54.9 7.8 54.1 0.8 53.3 C0.2 53.2 0.2 52.5 0.8 52.3 C9.2 50.4 20.6 48.7 35.2 48.0 Z",
  bottomArch:
    "M97.4 40.2 C96.4 50.6 93.8 60.4 88.6 67.2 C83.4 73.8 76.2 75.8 66.8 75.8 H42.8 C36.8 75.8 33.6 74.0 33.2 70.6 C34.5 66.4 37.8 63.0 42.0 60.8 C44.2 61.9 46.8 62.3 50.2 62.3 H66.2 C74.4 62.3 79.0 58.2 81.2 49.4 C87.4 47.6 93.0 44.5 97.4 40.2 Z",
  ascendingArrow:
    "M31.6 73.6 C26.6 70.6 24.4 66.0 25.4 60.4 C27.4 49.8 42.8 43.2 63.0 38.8 C69.8 37.3 75.6 35.8 80.2 34.1 L77.6 30.2 C85.8 30.2 93.8 29.0 99.6 26.8 C97.2 36.2 91.6 43.4 84.0 49.0 L83.4 43.4 C76.6 46.2 68.4 48.4 58.8 50.7 C42.4 54.6 32.0 59.8 30.2 66.8 C29.6 69.4 30.2 71.8 31.6 73.6 Z",
} as const;

interface LogoTokenPalette {
  readonly badgeBg: string;
  readonly ringStart: string;
  readonly ringEnd: string;
  readonly bodySolid: string;
  readonly arrow: string;
  readonly onBadgeBody: string;
  readonly onBadgeArrow: string;
  readonly divider: string;
  readonly wordmark: string;
  readonly tagline: string;
}

const TONE_PALETTES: Readonly<Record<OrduraLogoTone, LogoTokenPalette>> = {
  auto: {
    badgeBg: "var(--color-logo-badge-bg)",
    ringStart: "var(--color-logo-primary)",
    ringEnd: "var(--color-logo-primary-bright)",
    bodySolid: "var(--color-logo-primary)",
    arrow: "var(--color-logo-arrow)",
    onBadgeBody: "var(--color-logo-on-badge-primary)",
    onBadgeArrow: "var(--color-logo-on-badge-accent)",
    divider: "var(--color-logo-divider)",
    wordmark: "var(--color-logo-wordmark)",
    tagline: "var(--color-logo-tagline)",
  },
  light: {
    badgeBg: "var(--ordura-primary-700)",
    ringStart: "var(--ordura-primary-700)",
    ringEnd: "var(--ordura-primary-500)",
    bodySolid: "var(--ordura-primary-700)",
    arrow: "var(--ordura-accent-500)",
    onBadgeBody: "var(--ordura-surface)",
    onBadgeArrow: "var(--ordura-accent-500)",
    divider: "var(--ordura-text-secondary)",
    wordmark: "var(--ordura-primary-900)",
    tagline: "var(--ordura-text-secondary)",
  },
  dark: {
    badgeBg: "var(--ordura-primary-900)",
    ringStart: "var(--ordura-primary-700)",
    ringEnd: "var(--ordura-primary-500)",
    bodySolid: "var(--ordura-primary-500)",
    arrow: "var(--ordura-accent-500)",
    onBadgeBody: "var(--ordura-surface)",
    onBadgeArrow: "var(--ordura-accent-500)",
    divider: "var(--primitive-slate-300)",
    wordmark: "var(--ordura-surface)",
    tagline: "var(--primitive-slate-300)",
  },
  "mono-dark": {
    badgeBg: "var(--ordura-primary-900)",
    ringStart: "var(--ordura-primary-900)",
    ringEnd: "var(--ordura-primary-900)",
    bodySolid: "var(--ordura-primary-900)",
    arrow: "var(--ordura-primary-900)",
    onBadgeBody: "var(--ordura-surface)",
    onBadgeArrow: "var(--ordura-surface)",
    divider: "var(--ordura-primary-900)",
    wordmark: "var(--ordura-primary-900)",
    tagline: "var(--ordura-primary-900)",
  },
  "mono-light": {
    badgeBg: "var(--ordura-surface)",
    ringStart: "var(--ordura-surface)",
    ringEnd: "var(--ordura-surface)",
    bodySolid: "var(--ordura-surface)",
    arrow: "var(--ordura-surface)",
    onBadgeBody: "var(--ordura-primary-900)",
    onBadgeArrow: "var(--ordura-primary-900)",
    divider: "var(--ordura-surface)",
    wordmark: "var(--ordura-surface)",
    tagline: "var(--ordura-surface)",
  },
};

const PRODUCT_BADGE_BG: Readonly<Partial<Record<OrduraLogoProduct, string>>> = {
  restaurant: "var(--ordura-primary-700)",
  cashier: "var(--color-rail-surface)",
  admin: "var(--color-rail-surface)",
};

const APP_MARK_SIZE_CLASSES: Readonly<Record<OrduraLogoSize, string>> = {
  sm: "h-7 w-7",
  md: "h-9 w-9",
  lg: "h-12 w-12",
  xl: "h-14 w-14",
};

const FREE_MARK_SIZE_CLASSES: Readonly<Record<OrduraLogoSize, string>> = {
  sm: "h-6 w-[1.975rem]",
  md: "h-8 w-[2.63rem]",
  lg: "h-11 w-[3.62rem]",
  xl: "h-14 w-[4.6rem]",
};

const WORDMARK_SIZE_CLASSES: Readonly<Record<OrduraLogoSize, string>> = {
  sm: "text-sm",
  md: "text-lg",
  lg: "text-[1.75rem]",
  xl: "text-[2.125rem]",
};

const TAGLINE_SIZE_CLASSES: Readonly<Record<OrduraLogoSize, string>> = {
  sm: "text-[0.625rem]",
  md: "text-[0.6875rem]",
  lg: "text-xs",
  xl: "text-sm",
};

const DIVIDER_HEIGHT_CLASSES: Readonly<Record<OrduraLogoSize, string>> = {
  sm: "h-5",
  md: "h-7",
  lg: "h-10",
  xl: "h-12",
};

/**
 * Unified, 100% Design-Token-driven official ORDURA Logo component.
 * Matches `ORDURA Modern Brand System.png` across Light, Dark, Monochrome, and App Icon variants.
 */
export function OrduraLogo({
  variant = "mark",
  tone = "auto",
  size = "md",
  product = "brand",
  label = "ORDURA",
  tagline = "Restaurant Operations Platform",
  showTagline = false,
  decorative = false,
  className,
}: OrduraLogoProps) {
  const gradientId = useId();
  const basePalette = TONE_PALETTES[tone];
  const productBadgeOverride = tone === "auto" ? PRODUCT_BADGE_BG[product] : undefined;
  const palette: LogoTokenPalette = productBadgeOverride
    ? { ...basePalette, badgeBg: productBadgeOverride }
    : basePalette;

  const isAppMark = variant === "app-mark";
  const a11yProps = decorative
    ? { "aria-hidden": true as const }
    : { role: "img" as const, "aria-label": label };

  const renderMarkGeometry = (isInsideBadge: boolean) => {
    const topFill = isInsideBadge
      ? palette.onBadgeBody
      : tone === "mono-dark" || tone === "mono-light"
        ? palette.bodySolid
        : `url(#${gradientId})`;
    const bodyFill = isInsideBadge ? palette.onBadgeBody : palette.bodySolid;
    const arrowFill = isInsideBadge ? palette.onBadgeArrow : palette.arrow;

    return (
      <>
        {!isInsideBadge && tone !== "mono-dark" && tone !== "mono-light" ? (
          <defs>
            <linearGradient
              id={gradientId}
              x1="26"
              y1="66"
              x2="96"
              y2="6"
              gradientUnits="userSpaceOnUse"
            >
              <stop offset="0%" stopColor={palette.ringStart} />
              <stop offset="52%" stopColor={palette.ringStart} />
              <stop offset="100%" stopColor={palette.ringEnd} />
            </linearGradient>
          </defs>
        ) : null}
        <path data-ordura-logo-part="o-top" d={ORDURA_MARK_PATHS.topArch} fill={topFill} />
        <g data-ordura-logo-part="speed-lines" fill={bodyFill}>
          <path d={ORDURA_MARK_PATHS.speedLine1} />
          <path d={ORDURA_MARK_PATHS.speedLine2} />
          <path d={ORDURA_MARK_PATHS.speedLine3} />
        </g>
        <path data-ordura-logo-part="o-bottom" d={ORDURA_MARK_PATHS.bottomArch} fill={bodyFill} />
        <path
          data-ordura-logo-part="ascending-arrow"
          d={ORDURA_MARK_PATHS.ascendingArrow}
          fill={arrowFill}
        />
      </>
    );
  };

  const renderSvg = (overrideSizeClass?: string) => {
    if (isAppMark) {
      return (
        <svg
          viewBox="0 0 64 64"
          fill="none"
          className={cn("shrink-0", overrideSizeClass ?? APP_MARK_SIZE_CLASSES[size], className)}
          data-ordura-logo={variant}
          data-ordura-logo-tone={tone}
          data-ordura-logo-product={product}
          {...a11yProps}
        >
          <rect
            data-ordura-logo-part="badge"
            x="0.75"
            y="0.75"
            width="62.5"
            height="62.5"
            rx="14.25"
            fill={palette.badgeBg}
            stroke={
              product === "cashier" || product === "admin"
                ? "var(--color-rail-border)"
                : "none"
            }
            strokeWidth="1.5"
          />
          <g transform="translate(5 11.48) scale(0.54)">{renderMarkGeometry(true)}</g>
        </svg>
      );
    }

    return (
      <svg
        viewBox="0 0 100 76"
        fill="none"
        className={cn("shrink-0", overrideSizeClass ?? FREE_MARK_SIZE_CLASSES[size], className)}
        data-ordura-logo={variant}
        data-ordura-logo-tone={tone}
        data-ordura-logo-product={product}
        {...(variant === "full" ? { "aria-hidden": true } : a11yProps)}
      >
        {renderMarkGeometry(false)}
      </svg>
    );
  };

  if (variant === "mark" || variant === "app-mark") {
    return renderSvg();
  }

  if (variant === "wordmark") {
    return (
      <span
        dir="ltr"
        style={{ color: palette.wordmark }}
        className={cn(
          "inline-flex flex-col font-sans leading-none select-none",
          className,
        )}
        data-ordura-logo="wordmark"
        data-ordura-logo-tone={tone}
        {...a11yProps}
      >
        <span className={cn("font-extrabold tracking-[0.04em]", WORDMARK_SIZE_CLASSES[size])}>
          {label}
        </span>
        {showTagline ? (
          <span
            style={{ color: palette.tagline }}
            className={cn("mt-1 font-medium tracking-[0.01em]", TAGLINE_SIZE_CLASSES[size])}
          >
            {tagline}
          </span>
        ) : null}
      </span>
    );
  }

  return (
    <span
      dir="ltr"
      className={cn("inline-flex items-center gap-3 select-none", className)}
      data-ordura-logo="full"
      data-ordura-logo-tone={tone}
      data-ordura-logo-product={product}
      {...a11yProps}
    >
      {renderSvg(FREE_MARK_SIZE_CLASSES[size])}
      <span
        aria-hidden="true"
        style={{ backgroundColor: palette.divider }}
        className={cn("w-px shrink-0 opacity-65", DIVIDER_HEIGHT_CLASSES[size])}
      />
      <span aria-hidden="true" className="inline-flex flex-col leading-none text-left">
        <span
          style={{ color: palette.wordmark }}
          className={cn("font-sans font-extrabold tracking-[0.04em]", WORDMARK_SIZE_CLASSES[size])}
        >
          {label}
        </span>
        {showTagline ? (
          <span
            style={{ color: palette.tagline }}
            className={cn("mt-1 font-sans font-medium tracking-[0.01em]", TAGLINE_SIZE_CLASSES[size])}
          >
            {tagline}
          </span>
        ) : null}
      </span>
    </span>
  );
}
