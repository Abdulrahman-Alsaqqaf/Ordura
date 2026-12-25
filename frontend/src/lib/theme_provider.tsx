import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

export type ThemeMode = "light" | "dark" | "system";
export type ResolvedTheme = "light" | "dark";

export const THEME_STORAGE_KEY = "ordura_theme";
export const DEFAULT_THEME_MODE: ThemeMode = "light";

const LIGHT_THEME_COLOR = "#0B6670";
const DARK_THEME_COLOR = "#0B2E3B";

const DARK_MEDIA_QUERY = "(prefers-color-scheme: dark)";

export function is_valid_theme_mode(value: unknown): value is ThemeMode {
  return value === "light" || value === "dark" || value === "system";
}

export function get_system_theme(): ResolvedTheme {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return "light";
  }
  return window.matchMedia(DARK_MEDIA_QUERY).matches ? "dark" : "light";
}

export function resolve_theme_mode(
  mode: ThemeMode,
  systemTheme: ResolvedTheme = get_system_theme(),
): ResolvedTheme {
  return mode === "system" ? systemTheme : mode;
}

export function read_stored_theme_mode(): ThemeMode {
  if (typeof window === "undefined") {
    return DEFAULT_THEME_MODE;
  }
  try {
    const raw = window.localStorage.getItem(THEME_STORAGE_KEY);
    return is_valid_theme_mode(raw) ? raw : DEFAULT_THEME_MODE;
  } catch {
    return DEFAULT_THEME_MODE;
  }
}

export function write_stored_theme_mode(mode: ThemeMode): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, mode);
  } catch {
    // Storage may be blocked in strict privacy contexts; keep in-memory state working.
  }
}

export function apply_resolved_theme_to_document(resolved: ResolvedTheme): void {
  if (typeof document === "undefined") {
    return;
  }
  const root = document.documentElement;
  root.setAttribute("data-theme", resolved);
  root.style.colorScheme = resolved;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) {
    meta.setAttribute("content", resolved === "dark" ? DARK_THEME_COLOR : LIGHT_THEME_COLOR);
  }
}

export interface ThemeContextValue {
  readonly theme: ThemeMode;
  readonly resolvedTheme: ResolvedTheme;
  readonly set_theme: (next: ThemeMode) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export interface ThemeProviderProps {
  readonly children: ReactNode;
  readonly defaultTheme?: ThemeMode;
}

/**
 * Dual-theme runtime coordinator (`light` default, `dark`, `system`) (`F5.1`).
 * Persists preference strictly in `localStorage["ordura_theme"]` (never auth tokens),
 * listens to OS color-scheme changes while in `system` mode, and writes `data-theme` +
 * `color-scheme` + `<meta name="theme-color">` onto the root document element.
 */
export function ThemeProvider({ children, defaultTheme }: ThemeProviderProps) {
  const [theme, setThemeState] = useState<ThemeMode>(() =>
    defaultTheme ?? read_stored_theme_mode(),
  );
  const [systemTheme, setSystemTheme] = useState<ResolvedTheme>(() => get_system_theme());

  const resolvedTheme = resolve_theme_mode(theme, systemTheme);

  useEffect(() => {
    apply_resolved_theme_to_document(resolvedTheme);
  }, [resolvedTheme]);

  useEffect(() => {
    if (
      theme !== "system" ||
      typeof window === "undefined" ||
      typeof window.matchMedia !== "function"
    ) {
      return undefined;
    }

    const mediaQuery = window.matchMedia(DARK_MEDIA_QUERY);
    setSystemTheme(mediaQuery.matches ? "dark" : "light");

    const handleChange = (event: MediaQueryListEvent) => {
      setSystemTheme(event.matches ? "dark" : "light");
    };

    if (typeof mediaQuery.addEventListener === "function") {
      mediaQuery.addEventListener("change", handleChange);
      return () => {
        mediaQuery.removeEventListener("change", handleChange);
      };
    }

    mediaQuery.addListener(handleChange);
    return () => {
      mediaQuery.removeListener(handleChange);
    };
  }, [theme]);

  const set_theme = useCallback((next: ThemeMode) => {
    if (!is_valid_theme_mode(next)) {
      return;
    }
    setThemeState(next);
    if (next === "system") {
      setSystemTheme(get_system_theme());
    }
    write_stored_theme_mode(next);
  }, []);

  const contextValue = useMemo<ThemeContextValue>(
    () => ({ theme, resolvedTheme, set_theme }),
    [theme, resolvedTheme, set_theme],
  );

  return <ThemeContext.Provider value={contextValue}>{children}</ThemeContext.Provider>;
}

export function use_theme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) {
    throw new Error("use_theme must be used inside <ThemeProvider>.");
  }
  return ctx;
}
