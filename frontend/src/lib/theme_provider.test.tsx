import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { OrduraLogo } from "@/components/brand/ordura_logo";
import { ThemeToggle } from "@/components/brand/theme_toggle";
import {
  DEFAULT_THEME_MODE,
  THEME_STORAGE_KEY,
  ThemeProvider,
  use_theme,
} from "@/lib/theme_provider";

interface MockMediaQueryController {
  readonly setMatches: (next: boolean) => void;
  readonly getListenerCount: () => number;
}

function install_mock_match_media(initialMatches: boolean): MockMediaQueryController {
  let matches = initialMatches;
  const listeners = new Set<(event: MediaQueryListEvent) => void>();

  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      get matches() {
        return matches;
      },
      media: query,
      onchange: null,
      addEventListener: (_type: string, cb: (event: MediaQueryListEvent) => void) => {
        listeners.add(cb);
      },
      removeEventListener: (_type: string, cb: (event: MediaQueryListEvent) => void) => {
        listeners.delete(cb);
      },
      addListener: (cb: (event: MediaQueryListEvent) => void) => {
        listeners.add(cb);
      },
      removeListener: (cb: (event: MediaQueryListEvent) => void) => {
        listeners.delete(cb);
      },
      dispatchEvent: () => false,
    })),
  });

  return {
    setMatches(next: boolean) {
      matches = next;
      const evt = { matches: next, media: "(prefers-color-scheme: dark)" } as MediaQueryListEvent;
      for (const listener of [...listeners]) {
        listener(evt);
      }
    },
    getListenerCount: () => listeners.size,
  };
}

function ThemeProbe() {
  const { theme, resolvedTheme, set_theme } = use_theme();
  return (
    <div>
      <span data-testid="theme-mode">{theme}</span>
      <span data-testid="resolved-theme">{resolvedTheme}</span>
      <button type="button" onClick={() => set_theme("dark")}>
        force-dark
      </button>
      <ThemeToggle />
    </div>
  );
}

function parse_css_block_vars(cssText: string, selectorRegex: RegExp): Record<string, string> {
  const match = selectorRegex.exec(cssText);
  if (!match || !match[1]) {
    return {};
  }
  const vars: Record<string, string> = {};
  for (const m of match[1].matchAll(/(--[a-zA-Z0-9-]+)\s*:\s*([^;]+);/g)) {
    vars[m[1]!] = m[2]!.trim();
  }
  return vars;
}

function resolve_css_var(tokenName: string, vars: Record<string, string>, depth = 0): string {
  if (depth > 10) {
    return "";
  }
  const raw = vars[tokenName]?.trim() ?? "";
  const ref = /^var\((--[a-zA-Z0-9-]+)\)$/.exec(raw);
  if (ref && ref[1]) {
    return resolve_css_var(ref[1], vars, depth + 1);
  }
  return raw;
}

function compute_wcag_contrast(hexA: string, hexB: string): number {
  const toLinear = (channel255: number) => {
    const srgb = channel255 / 255;
    return srgb <= 0.03928 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4;
  };
  const relLum = (hex: string) => {
    const clean = hex.replace(/^#/, "");
    const r = Number.parseInt(clean.slice(0, 2), 16);
    const g = Number.parseInt(clean.slice(2, 4), 16);
    const b = Number.parseInt(clean.slice(4, 6), 16);
    return 0.2126 * toLinear(r) + 0.7152 * toLinear(g) + 0.0722 * toLinear(b);
  };
  const l1 = relLum(hexA);
  const l2 = relLum(hexB);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

describe("F5.1 — Brand Identity, Dual Theme Foundation & WCAG Contrast", () => {
  let themeColorMeta: HTMLMetaElement;

  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.setAttribute("dir", "rtl");
    document.documentElement.setAttribute("data-theme", "light");
    document.documentElement.style.colorScheme = "light";
    themeColorMeta = document.createElement("meta");
    themeColorMeta.setAttribute("name", "theme-color");
    themeColorMeta.setAttribute("content", "#0B6670");
    document.head.appendChild(themeColorMeta);
  });

  afterEach(() => {
    themeColorMeta.remove();
    vi.restoreAllMocks();
  });

  it("defaults strictly to light mode even when OS prefers dark, persists light/dark/system, and preserves RTL", async () => {
    const user = userEvent.setup();
    install_mock_match_media(true);

    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );

    expect(DEFAULT_THEME_MODE).toBe("light");
    expect(screen.getByTestId("theme-mode")).toHaveTextContent("light");
    expect(screen.getByTestId("resolved-theme")).toHaveTextContent("light");
    expect(document.documentElement).toHaveAttribute("data-theme", "light");
    expect(document.documentElement).toHaveAttribute("dir", "rtl");
    expect(document.documentElement.style.colorScheme).toBe("light");

    const toggleGroup = screen.getByRole("group", { name: /اختيار مظهر الواجهة/i });
    const lightBtn = within(toggleGroup).getByRole("button", { name: /المظهر الفاتح/i });
    const darkBtn = within(toggleGroup).getByRole("button", { name: /المظهر الداكن/i });
    const systemBtn = within(toggleGroup).getByRole("button", { name: /تلقائي حسب النظام/i });

    expect(lightBtn).toHaveAttribute("aria-pressed", "true");
    expect(darkBtn).toHaveAttribute("aria-pressed", "false");

    // Switch to Dark -> persisted and reflected on <html> and <meta name="theme-color">
    await user.click(darkBtn);
    expect(screen.getByTestId("theme-mode")).toHaveTextContent("dark");
    expect(screen.getByTestId("resolved-theme")).toHaveTextContent("dark");
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
    expect(document.documentElement.style.colorScheme).toBe("dark");
    expect(themeColorMeta.getAttribute("content")).toBe("#0B2E3B");
    expect(document.documentElement).toHaveAttribute("dir", "rtl");
    expect(darkBtn).toHaveAttribute("aria-pressed", "true");

    // Switch to System -> tracks OS prefersDark=true
    await user.click(systemBtn);
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("system");
    expect(screen.getByTestId("resolved-theme")).toHaveTextContent("dark");
    expect(systemBtn).toHaveAttribute("aria-pressed", "true");
  });

  it("restores saved preference on mount, responds live to OS changes ONLY in system mode, and fails safe on invalid/blocked storage", async () => {
    const user = userEvent.setup();
    const mediaCtrl = install_mock_match_media(false);

    // 1. Saved "system" restores and reacts live to OS dark/light flips
    window.localStorage.setItem(THEME_STORAGE_KEY, "system");
    const view = render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("theme-mode")).toHaveTextContent("system");
    expect(screen.getByTestId("resolved-theme")).toHaveTextContent("light");

    act(() => {
      mediaCtrl.setMatches(true);
    });
    expect(screen.getByTestId("resolved-theme")).toHaveTextContent("dark");
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");

    // Switching explicitly to "light" stops OS changes from flipping theme
    await user.click(screen.getByRole("button", { name: /المظهر الفاتح/i }));
    act(() => {
      mediaCtrl.setMatches(false);
      mediaCtrl.setMatches(true);
    });
    expect(screen.getByTestId("theme-mode")).toHaveTextContent("light");
    expect(screen.getByTestId("resolved-theme")).toHaveTextContent("light");
    view.unmount();

    // 2. Invalid stored value falls back safely to "light"
    window.localStorage.setItem(THEME_STORAGE_KEY, "neon-purple");
    const invalidView = render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("theme-mode")).toHaveTextContent("light");
    invalidView.unmount();

    // 3. Throwing localStorage fails safe to "light"
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });
    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("theme-mode")).toHaveTextContent("light");
    await user.click(screen.getByRole("button", { name: /المظهر الداكن/i }));
    expect(screen.getByTestId("resolved-theme")).toHaveTextContent("dark");
  });

  it("renders official ORDURA Modern Brand System SVG geometry, token-only TSX, and validates all standalone public SVG assets", () => {
    const { rerender } = render(<OrduraLogo variant="full" tone="auto" size="lg" showTagline />);
    const fullLogo = screen.getByRole("img", { name: "ORDURA" });
    expect(fullLogo).toHaveAttribute("data-ordura-logo", "full");
    expect(fullLogo).toHaveAttribute("data-ordura-logo-tone", "auto");
    expect(fullLogo.querySelector('[data-ordura-logo-part="o-top"]')).not.toBeNull();
    expect(fullLogo.querySelector('[data-ordura-logo-part="o-bottom"]')).not.toBeNull();
    expect(fullLogo.querySelectorAll('[data-ordura-logo-part="speed-lines"] path')).toHaveLength(3);
    expect(fullLogo.querySelector('[data-ordura-logo-part="ascending-arrow"]')).not.toBeNull();

    // Ensure React logo & login page use strictly CSS Design Tokens (zero hardcoded hex)
    const logoSource = readFileSync(
      path.resolve(process.cwd(), "src/components/brand/ordura_logo.tsx"),
      "utf-8",
    );
    expect(logoSource).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    const loginSource = readFileSync(
      path.resolve(process.cwd(), "src/features/auth/login_page.tsx"),
      "utf-8",
    );
    expect(loginSource).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);

    rerender(<OrduraLogo variant="app-mark" tone="mono-dark" size="sm" decorative />);
    expect(screen.queryByRole("img", { name: "ORDURA" })).not.toBeInTheDocument();

    const publicAssets = [
      "public/favicon.svg",
      "public/brand/ordura_logo_mark_app.svg",
      "public/brand/ordura_logo_mark_light.svg",
      "public/brand/ordura_logo_mark_dark.svg",
      "public/brand/ordura_logo_mark_mono_dark.svg",
      "public/brand/ordura_logo_mark_mono_light.svg",
      "public/brand/ordura_logo_full_light.svg",
      "public/brand/ordura_logo_full_dark.svg",
      "public/brand/ordura_logo_full_mono_dark.svg",
      "public/brand/ordura_logo_full_mono_light.svg",
    ];
    for (const rel of publicAssets) {
      const abs = path.resolve(process.cwd(), rel);
      expect(existsSync(abs), `Missing SVG asset: ${rel}`).toBe(true);
      const svg = readFileSync(abs, "utf-8");
      expect(svg).toContain("<svg");
      expect(svg).toContain("viewBox=");
      expect(svg).toContain("M27.2 26.2");
      expect(svg).toContain("M31.6 73.6");
      expect(svg).not.toMatch(/<script|<image|data:image\//i);
    }

    // Confirm index.html uses self-hosted IBM Plex fonts (no external Google Fonts CDN) + anti-FOUC bootstrap
    const indexHtml = readFileSync(path.resolve(process.cwd(), "index.html"), "utf-8");
    expect(indexHtml).not.toContain("fonts.googleapis.com");
    expect(indexHtml).not.toContain("fonts.gstatic.com");
    expect(indexHtml).toContain("/fonts/ibm_plex_sans_arabic_arabic_400.woff2");
    expect(indexHtml).toContain('var key = "ordura_theme"');
    expect(indexHtml).toContain('dir="rtl"');

    // Confirm local licensed OFL-1.1 font files and @font-face declarations exist
    expect(existsSync(path.resolve(process.cwd(), "public/fonts/OFL_LICENSE.txt"))).toBe(true);
    const fontsCss = readFileSync(path.resolve(process.cwd(), "src/styles/fonts.css"), "utf-8");
    expect(fontsCss).toContain("IBM Plex Sans Arabic");
    expect(fontsCss).toContain("IBM Plex Sans");
    expect(fontsCss).toContain("IBM Plex Mono");
  });

  it("passes WCAG 2.1 AA contrast (>= 4.5:1 text, >= 3.0:1 UI/logo) across BOTH Light and Dark token sets", () => {
    const cssText = readFileSync(path.resolve(process.cwd(), "src/styles/tokens.css"), "utf-8");
    const lightVars = parse_css_block_vars(cssText, /:root\s*\{([\s\S]*?)\n\}/);
    const darkOverrides = parse_css_block_vars(
      cssText,
      /\[data-theme="dark"\]\s*\{([\s\S]*?)\n\}/,
    );
    const darkVars = { ...lightVars, ...darkOverrides };

    // Assert every semantic theme pair in both Light and Dark modes
    for (const [modeName, vars] of [
      ["light", lightVars],
      ["dark", darkVars],
    ] as const) {
      const bgCanvas = resolve_css_var("--color-bg-canvas", vars);
      const bgSurface = resolve_css_var("--color-bg-surface", vars);
      const bgElevated = resolve_css_var("--color-bg-elevated", vars);
      const bgSubtle = resolve_css_var("--color-bg-subtle", vars);
      const bgBrandSubtle = resolve_css_var("--color-bg-brand-subtle", vars);
      const bgAccentSubtle = resolve_css_var("--color-bg-accent-subtle", vars);

      const textPrimary = resolve_css_var("--color-text-primary", vars);
      const textSecondary = resolve_css_var("--color-text-secondary", vars);
      const textMuted = resolve_css_var("--color-text-muted", vars);
      const textBrand = resolve_css_var("--color-text-brand", vars);
      const textAccent = resolve_css_var("--color-text-accent", vars);

      const borderControl = resolve_css_var("--color-border-control", vars);
      const focusRing = resolve_css_var("--color-focus-ring", vars);

      const primary = resolve_css_var("--color-action-primary", vars);
      const primaryFg = resolve_css_var("--color-action-primary-fg", vars);
      const accent = resolve_css_var("--color-action-accent", vars);
      const accentFg = resolve_css_var("--color-action-accent-fg", vars);
      const secondary = resolve_css_var("--color-action-secondary", vars);
      const secondaryFg = resolve_css_var("--color-action-secondary-fg", vars);
      const destructive = resolve_css_var("--color-action-destructive", vars);
      const destructiveFg = resolve_css_var("--color-action-destructive-fg", vars);

      const assertMin = (label: string, fg: string, bg: string, min: number) => {
        const ratio = compute_wcag_contrast(fg, bg);
        expect(ratio, `[${modeName}] ${label} (${fg} on ${bg})`).toBeGreaterThanOrEqual(min);
      };

      // Text hierarchy (>= 4.5:1)
      assertMin("text-primary / canvas", textPrimary, bgCanvas, 4.5);
      assertMin("text-primary / surface", textPrimary, bgSurface, 4.5);
      assertMin("text-primary / elevated", textPrimary, bgElevated, 4.5);
      assertMin("text-secondary / surface", textSecondary, bgSurface, 4.5);
      assertMin("text-secondary / subtle", textSecondary, bgSubtle, 4.5);
      assertMin("text-secondary / brand-subtle", textSecondary, bgBrandSubtle, 4.5);
      assertMin("text-muted / surface", textMuted, bgSurface, 4.5);
      assertMin("text-muted / canvas", textMuted, bgCanvas, 4.5);
      assertMin("text-muted / subtle", textMuted, bgSubtle, 4.5);
      assertMin("text-muted / brand-subtle", textMuted, bgBrandSubtle, 4.5);
      assertMin("text-brand / surface", textBrand, bgSurface, 4.5);
      assertMin("text-brand / brand-subtle", textBrand, bgBrandSubtle, 4.5);
      assertMin("text-accent / surface", textAccent, bgSurface, 4.5);
      assertMin("text-accent / accent-subtle", textAccent, bgAccentSubtle, 4.5);

      // Action buttons (>= 4.5:1)
      assertMin("primary-fg / primary", primaryFg, primary, 4.5);
      assertMin("accent-fg / accent", accentFg, accent, 4.5);
      assertMin("secondary-fg / secondary", secondaryFg, secondary, 4.5);
      assertMin("destructive-fg / destructive", destructiveFg, destructive, 4.5);

      // Non-text UI control borders & focus rings (>= 3.0:1)
      assertMin("border-control / surface", borderControl, bgSurface, 3.0);
      assertMin("border-control / canvas", borderControl, bgCanvas, 3.0);
      assertMin("border-control / subtle", borderControl, bgSubtle, 3.0);
      assertMin("focus-ring / surface", focusRing, bgSurface, 3.0);
      assertMin("focus-ring / canvas", focusRing, bgCanvas, 3.0);

      // Converging Hub Logo mark colors (>= 3.0:1)
      const logoBadge = resolve_css_var("--color-logo-badge-bg", vars);
      const logoOnBadgePrimary = resolve_css_var("--color-logo-on-badge-primary", vars);
      const logoOnBadgeAccent = resolve_css_var("--color-logo-on-badge-accent", vars);
      const logoPrimary = resolve_css_var("--color-logo-primary", vars);
      const logoAccent = resolve_css_var("--color-logo-accent", vars);
      assertMin("logo-on-badge-primary / badge", logoOnBadgePrimary, logoBadge, 3.0);
      assertMin("logo-on-badge-accent / badge", logoOnBadgeAccent, logoBadge, 3.0);
      assertMin("logo-primary / surface", logoPrimary, bgSurface, 3.0);
      assertMin("logo-accent / surface", logoAccent, bgSurface, 3.0);

      // All 8 System / Order Status palettes (>= 4.5:1)
      for (const status of [
        "success",
        "warning",
        "danger",
        "info",
        "accent",
        "neutral",
        "carnelian",
        "delivered",
      ] as const) {
        const sBg = resolve_css_var(`--color-status-${status}-bg`, vars);
        const sFg = resolve_css_var(`--color-status-${status}-fg`, vars);
        assertMin(`status-${status}`, sFg, sBg, 4.5);
      }

      // Dark rail controls including CashierShell ThemeToggle surface="rail" (M-1)
      const railBg = resolve_css_var("--color-rail-bg", vars);
      const railSurface = resolve_css_var("--color-rail-surface", vars);
      const railHover = resolve_css_var("--color-rail-hover", vars);
      const railFg = resolve_css_var("--color-rail-fg", vars);
      const railMuted = resolve_css_var("--color-rail-muted", vars);
      const railActiveBg = resolve_css_var("--color-rail-active-bg", vars);
      const railActiveFg = resolve_css_var("--color-rail-active-fg", vars);
      const railAdminSub = resolve_css_var("--color-rail-subtitle-admin", vars);
      const railHighlight = resolve_css_var("--color-rail-highlight", vars);

      assertMin("rail-muted / rail-surface (ThemeToggle inactive)", railMuted, railSurface, 4.5);
      assertMin("rail-fg / rail-hover (ThemeToggle hover)", railFg, railHover, 4.5);
      assertMin("rail-highlight / rail-bg (ThemeToggle active)", railHighlight, railBg, 4.5);
      assertMin("rail-active-fg / rail-active-bg", railActiveFg, railActiveBg, 4.5);
      assertMin("rail-admin-subtitle / rail-bg", railAdminSub, railBg, 4.5);
    }
  });
});
