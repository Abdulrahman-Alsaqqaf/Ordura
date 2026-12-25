/**
 * Strictly in-memory Access Token store.
 *
 * Security invariant (ORDURA Phase 3 Contract §5.1):
 * Access tokens MUST NEVER be persisted to localStorage, sessionStorage, or cookies.
 */
export interface MemoryTokenStore {
  get_token(): string | null;
  set_token(token: string | null): void;
  clear_token(): void;
  has_token(): boolean;
}

export function create_memory_token_store(): MemoryTokenStore {
  let accessToken: string | null = null;

  return {
    get_token(): string | null {
      return accessToken;
    },
    set_token(token: string | null): void {
      const normalized = token?.trim() ?? "";
      accessToken = normalized === "" ? null : normalized;
    },
    clear_token(): void {
      accessToken = null;
    },
    has_token(): boolean {
      return accessToken !== null;
    },
  };
}
