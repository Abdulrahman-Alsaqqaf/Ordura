import { useCallback, useState } from "react";
import { is_api_error } from "@/api/api_error";
import { use_api_client } from "@/app/api_client_context";

const AT_ONCE = 3;

export interface ResendProgress {
  readonly itemId: string;
  readonly sent: number;
  readonly running: boolean;
}

/** Sends again every update a delivery app did not take, a few at a time so progress can be shown. */
export function use_resend_updates() {
  const client = use_api_client();
  const [progress, setProgress] = useState<ResendProgress | null>(null);

  const resend = useCallback(
    async (itemId: string, branchId: string): Promise<{ sent: number; failed: number }> => {
      setProgress({ itemId, sent: 0, running: true });
      let sent = 0;
      let failed = 0;
      try {
        const events = await client.list_sync_events({ sync_status: "FAILED", limit: 100 });
        const waiting = events.filter((event) => !event.branch_id || event.branch_id === branchId);
        for (let start = 0; start < waiting.length; start += AT_ONCE) {
          const results = await Promise.allSettled(
            waiting.slice(start, start + AT_ONCE).map((event) => client.retry_sync_event(event.id)),
          );
          for (const result of results) {
            if (result.status === "fulfilled") sent += 1;
            // 409: a newer update already took its place, so there is nothing left to send.
            else if (!is_api_error(result.reason) || result.reason.status !== 409) failed += 1;
          }
          setProgress({ itemId, sent, running: true });
        }
        return { sent, failed };
      } finally {
        setProgress((current) => (current ? { ...current, running: false } : null));
      }
    },
    [client],
  );

  return { progress, resend, clear: useCallback(() => setProgress(null), []) };
}
