import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import type { PasswordResetRequestDTO } from "@/api/api_types";
import { use_api_client } from "@/app/api_client_context";
import { Button } from "@/components/ui/button";
import { format_datetime_ar } from "@/lib/format_datetime";
import { use_auth } from "./auth_context";
import { PasswordDialog } from "./password_dialog";
import { get_role_label_ar } from "./role_utils";

/** Open requests that the signed-in admin can answer; staff roles never ask for them. */
export function use_password_reset_requests() {
  const api = use_api_client();
  const { user } = use_auth();
  return useQuery({
    queryKey: ["password-reset-requests", user?.id],
    queryFn: ({ signal }) => api.list_password_reset_requests!({ signal }),
    enabled:
      Boolean(api.list_password_reset_requests) &&
      (user?.role === "RESTAURANT_ADMIN" || user?.role === "PLATFORM_SUPER_ADMIN"),
    refetchInterval: 60_000,
    retry: false,
  });
}

export function PasswordResetRequests() {
  const { user } = use_auth();
  const query = use_password_reset_requests();
  const [chosen, setChosen] = useState<PasswordResetRequestDTO | null>(null);
  const [doneFor, setDoneFor] = useState<string | null>(null);
  const requests = query.data ?? [];

  return (
    <>
      {doneFor ? (
        <div
          role="status"
          className="rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] px-3 py-2 text-sm font-medium text-[var(--color-status-success-fg)]"
        >
          تغيّرت كلمة مرور {doneFor}. أبلغه بالكلمة الجديدة.
        </div>
      ) : null}
      {requests.length > 0 ? (
        <section
          aria-labelledby="password-requests"
          className="min-w-0 rounded-[var(--comp-card-radius)] border border-[var(--color-status-warning-border)] bg-[var(--color-bg-surface)] p-4 sm:p-5"
        >
          <h2 id="password-requests" className="m-0 text-base font-bold text-[var(--color-text-primary)]">
            طلبات استعادة كلمة المرور
          </h2>
          <p className="m-0 mt-1 text-sm text-[var(--color-text-secondary)]">
            تأكد من صاحب الحساب بنفسك قبل أن تعطيه كلمة جديدة.
          </p>
          <ul className="m-0 mt-2 list-none divide-y divide-[var(--color-border-subtle)] p-0">
            {requests.map((request) => (
              <li key={request.user_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div className="min-w-0">
                  <p className="m-0 text-sm font-semibold text-[var(--color-text-primary)]">
                    {request.full_name}، {get_role_label_ar(request.role)}
                    {user?.role === "PLATFORM_SUPER_ADMIN" ? ` في ${request.restaurant_name}` : null}
                  </p>
                  <p className="m-0 mt-0.5 text-sm text-[var(--color-text-secondary)]">
                    <bdi>{request.email}</bdi>، {format_datetime_ar(request.requested_at)}
                  </p>
                </div>
                <Button type="button" variant="secondary" onClick={() => setChosen(request)}>
                  تعيين كلمة جديدة
                </Button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {chosen ? (
        <PasswordDialog
          open
          account={chosen}
          onClose={() => setChosen(null)}
          onReset={() => {
            setDoneFor(chosen.full_name);
            void query.refetch();
          }}
        />
      ) : null}
    </>
  );
}
