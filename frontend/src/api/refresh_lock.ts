const REFRESH_LOCK_NAME = "ordura-auth-refresh";
const MAX_WAIT_MS = 10_000;

/**
 * Lets one browser tab refresh the session at a time. The refresh cookie is shared by all tabs and
 * changes on every refresh, so a waiting tab then sends the new cookie instead of the used one.
 * Runs the task directly where the Web Locks API is missing, or when another tab holds the lock
 * for too long; the server's replay window covers those cases.
 */
export async function run_exclusive_refresh<T>(task: () => Promise<T>): Promise<T> {
  const locks = globalThis.navigator?.locks;
  if (!locks) {
    return task();
  }
  let started = false;
  try {
    return await locks.request(
      REFRESH_LOCK_NAME,
      { signal: AbortSignal.timeout(MAX_WAIT_MS) },
      () => {
        started = true;
        return task();
      },
    );
  } catch (error) {
    if (started) {
      throw error;
    }
    return task();
  }
}
