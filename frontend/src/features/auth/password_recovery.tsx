import { useState, type FormEvent } from "react";
import { is_api_error } from "@/api/api_error";
import { use_api_client } from "@/app/api_client_context";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

export interface PasswordRecoveryProps {
  readonly initialEmail: string;
  readonly onBack: () => void;
}

/** Sends the request to whoever manages the account; accounts here have no mailbox to send a link to. */
export function PasswordRecovery({ initialEmail, onBack }: PasswordRecoveryProps) {
  const api = use_api_client();
  const [email, setEmail] = useState(initialEmail);
  const [state, setState] = useState<"idle" | "busy" | "sent">("idle");
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) {
      setError("أدخل البريد الإلكتروني لحسابك.");
      return;
    }
    setError(null);
    setState("busy");
    try {
      await api.request_password_reset?.(email.trim());
      setState("sent");
    } catch (cause) {
      setState("idle");
      setError(
        is_api_error(cause) && cause.status === 429
          ? "أرسلت طلبات كثيرة. انتظر قليلاً ثم أعد المحاولة."
          : "تعذّر إرسال الطلب. تحقق من الاتصال ثم أعد المحاولة.",
      );
    }
  };

  return (
    <>
      <h1 className="m-0 text-[2rem] font-bold leading-snug text-[var(--color-text-primary)]">
        استعادة كلمة المرور
      </h1>
      {state === "sent" ? (
        <p role="status" className="m-0 text-base leading-relaxed text-[var(--color-text-primary)]">
          إذا كان <bdi className="font-semibold">{email.trim()}</bdi> مسجلاً لدينا، فقد وصل طلبك إلى المسؤول عن
          حسابك. سيعيّن لك كلمة مرور جديدة ويبلغك بها.
        </p>
      ) : (
        <form onSubmit={(event) => void submit(event)} noValidate className="space-y-5">
          <div className="space-y-1.5">
            <Label htmlFor="recovery-email">البريد الإلكتروني</Label>
            <Input
              id="recovery-email"
              type="email"
              autoComplete="email"
              autoFocus
              dir="ltr"
              placeholder="name@restaurant.ye"
              className="h-12 text-left text-base"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              disabled={state === "busy"}
              aria-invalid={error !== null}
              aria-describedby={error ? "recovery-error" : undefined}
            />
            {error ? (
              <p id="recovery-error" role="alert" className="m-0 text-xs text-[var(--color-status-danger-fg)]">
                {error}
              </p>
            ) : null}
          </div>
          <Button type="submit" className="min-h-12 w-full" size="lg" isLoading={state === "busy"}>
            أرسل الطلب
          </Button>
        </form>
      )}
      <Button type="button" variant="ghost" className="min-h-11 self-center" onClick={onBack}>
        العودة إلى تسجيل الدخول
      </Button>
    </>
  );
}
