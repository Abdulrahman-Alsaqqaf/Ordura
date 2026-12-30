import { useQueryClient } from "@tanstack/react-query";
import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { is_temporary_api_error } from "@/api/api_error";
import type { CurrentUserResponse, LoginRequest } from "@/api/api_types";
import {
  use_api_client,
  use_session_invalidation_subscription,
} from "@/app/api_client_context";

export type AuthStatus = "bootstrapping" | "authenticated" | "unauthenticated";
export type AuthNoticeReason = "session_expired" | "logged_out" | null;

export interface AuthContextValue {
  readonly status: AuthStatus;
  readonly user: CurrentUserResponse | null;
  readonly notice: AuthNoticeReason;
  readonly isLoggingOut: boolean;
  /** Set while bootstrap waits to retry because the server cannot answer for now. */
  readonly retry_bootstrap: (() => void) | null;
  readonly login: (payload: LoginRequest) => Promise<CurrentUserResponse>;
  readonly logout: () => Promise<void>;
  readonly clear_notice: () => void;
}

/** Waits between bootstrap attempts; the free server can need about 30 seconds to wake up. */
const BOOTSTRAP_RETRY_SECONDS = [2, 4, 8, 15] as const;

const AuthContext = createContext<AuthContextValue | null>(null);

export interface AuthProviderProps {
  readonly children: ReactNode;
}

export function AuthProvider({ children }: AuthProviderProps) {
  const apiClient = use_api_client();
  const subscribeSessionInvalidation = use_session_invalidation_subscription();
  const queryClient = useQueryClient();

  const [status, setStatus] = useState<AuthStatus>("bootstrapping");
  const [user, setUser] = useState<CurrentUserResponse | null>(null);
  const [notice, setNotice] = useState<AuthNoticeReason>(null);
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [retryBootstrap, setRetryBootstrap] = useState<(() => void) | null>(null);

  const authOpIdRef = useRef(0);
  const statusRef = useRef<AuthStatus>(status);
  statusRef.current = status;
  const userRef = useRef<CurrentUserResponse | null>(user);
  userRef.current = user;
  // MAJ-4: Track the latest intentional auth transition by operation ID (never a shared boolean)
  // so overlapping login/logout calls cannot clear or mask newer session state.
  const activeIntentionalOpIdRef = useRef<number | null>(null);
  const activeLogoutOpIdRef = useRef<number | null>(null);

  // Subscribe to unexpected session invalidations from HttpClient (e.g. refresh failed / Max 1 Retry exceeded)
  useEffect(() => {
    return subscribeSessionInvalidation(() => {
      if (
        activeIntentionalOpIdRef.current !== null &&
        activeIntentionalOpIdRef.current === authOpIdRef.current
      ) {
        return;
      }
      authOpIdRef.current += 1;
      const wasAuthenticated = statusRef.current === "authenticated";
      setUser(null);
      setStatus("unauthenticated");
      if (wasAuthenticated) {
        setNotice("session_expired");
      }
    });
  }, [subscribeSessionInvalidation]);

  // Clear QueryClient deterministically AFTER React commits `unauthenticated` and unmounts
  // protected routes (covers `logged_out`, `session_expired`, and failed account switches),
  // closing the race window where clearing while `useQuery` observers are still mounted
  // triggers immediate unauthenticated refetches -> 401 responses. Guarded by `authOpIdRef`
  // so a newer login is never cleared, with zero artificial delays.
  useLayoutEffect(() => {
    if (status !== "unauthenticated") {
      return;
    }
    if (activeIntentionalOpIdRef.current !== null) {
      return;
    }
    const capturedOpId = authOpIdRef.current;
    const cancelPromise = queryClient.cancelQueries();
    queryClient.clear();
    void cancelPromise.finally(() => {
      if (
        authOpIdRef.current === capturedOpId &&
        statusRef.current === "unauthenticated" &&
        activeIntentionalOpIdRef.current === null
      ) {
        queryClient.clear();
      }
    });
  }, [status, notice, queryClient]);

  // Run Session Bootstrap once on mount (or when apiClient instance changes)
  useEffect(() => {
    let cancelled = false;
    const opId = ++authOpIdRef.current;

    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;

    setStatus("bootstrapping");

    const run_bootstrap = async () => {
      clearTimeout(retryTimer);
      setRetryBootstrap(null);
      try {
        const bootstrappedUser = await apiClient.bootstrap_session();
        if (cancelled || authOpIdRef.current !== opId) {
          return;
        }

        if (bootstrappedUser) {
          setUser(bootstrappedUser);
          setStatus("authenticated");
          setNotice(null);
        } else {
          setUser(null);
          setStatus("unauthenticated");
        }
      } catch (error) {
        if (cancelled || authOpIdRef.current !== opId) {
          return;
        }
        if (is_temporary_api_error(error)) {
          const delaySeconds =
            error.retryAfterSeconds ??
            BOOTSTRAP_RETRY_SECONDS[Math.min(failures, BOOTSTRAP_RETRY_SECONDS.length - 1)]!;
          failures += 1;
          retryTimer = setTimeout(() => void run_bootstrap(), Math.max(1, delaySeconds) * 1000);
          setRetryBootstrap(() => () => void run_bootstrap());
          return;
        }
        queryClient.clear();
        setUser(null);
        setStatus("unauthenticated");
      }
    };
    void run_bootstrap();

    return () => {
      cancelled = true;
      clearTimeout(retryTimer);
    };
  }, [apiClient, queryClient]);

  const login = useCallback(
    async (payload: LoginRequest): Promise<CurrentUserResponse> => {
      const opId = ++authOpIdRef.current;
      const hadActiveSession =
        userRef.current !== null || statusRef.current === "authenticated";

      // Supersede any slower in-flight logout UI state immediately (MAJ-4)
      activeIntentionalOpIdRef.current = opId;
      activeLogoutOpIdRef.current = null;
      setIsLoggingOut(false);

      try {
        // MAJ-4 / O-3: Guarantee previous user's session & cached tenant data are cleared
        // immediately before starting an account switch so a failed login can NEVER leave
        // AuthProvider in `authenticated` while HttpClient/MockApiClient cleared the token.
        if (hadActiveSession) {
          void queryClient.cancelQueries();
          setUser(null);
          setStatus("unauthenticated");
          setNotice(null);
        }

        const result = await apiClient.login(payload);

        if (authOpIdRef.current !== opId) {
          throw new Error("Login superseded by a newer authentication action.");
        }

        // Belt-and-suspenders O-3 guard: clear any lingering cached data before mounting new user's views
        queryClient.clear();
        setUser(result.user);
        setStatus("authenticated");
        setNotice(null);
        return result.user;
      } catch (error) {
        if (authOpIdRef.current === opId && hadActiveSession) {
          queryClient.clear();
          setUser(null);
          setStatus("unauthenticated");
        }
        throw error;
      } finally {
        if (activeIntentionalOpIdRef.current === opId) {
          activeIntentionalOpIdRef.current = null;
        }
      }
    },
    [apiClient, queryClient],
  );

  const logout = useCallback(async (): Promise<void> => {
    const opId = ++authOpIdRef.current;
    activeIntentionalOpIdRef.current = opId;
    activeLogoutOpIdRef.current = opId;
    setIsLoggingOut(true);

    // Abort any in-flight protected queries immediately when logout begins so pending
    // requests are canceled cleanly and cannot race or repopulate cached tenant data.
    const cancelPromise = queryClient.cancelQueries();

    try {
      await apiClient.logout();
    } finally {
      // Contract §5.2.ج: ALWAYS end local session inside finally even on /logout failure,
      // guarded by `opId` so a slow logout can NEVER clobber a newer login session (MAJ-4).
      // Reset intentional refs BEFORE transitioning `status` to `unauthenticated` so
      // `useLayoutEffect` clears QueryClient deterministically AFTER protected routes unmount.
      if (activeLogoutOpIdRef.current === opId) {
        activeLogoutOpIdRef.current = null;
        setIsLoggingOut(false);
      }
      if (activeIntentionalOpIdRef.current === opId) {
        activeIntentionalOpIdRef.current = null;
      }
      if (authOpIdRef.current === opId) {
        setUser(null);
        setStatus("unauthenticated");
        setNotice("logged_out");
      }
      void cancelPromise.finally(() => {
        if (
          authOpIdRef.current === opId &&
          statusRef.current === "unauthenticated" &&
          activeIntentionalOpIdRef.current === null
        ) {
          queryClient.clear();
        }
      });
    }
  }, [apiClient, queryClient]);

  const clear_notice = useCallback(() => {
    setNotice(null);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      notice,
      isLoggingOut,
      retry_bootstrap: retryBootstrap,
      login,
      logout,
      clear_notice,
    }),
    [status, user, notice, isLoggingOut, retryBootstrap, login, logout, clear_notice],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function use_auth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("use_auth must be used within AuthProvider.");
  }
  return ctx;
}
