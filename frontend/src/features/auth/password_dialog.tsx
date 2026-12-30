import { useEffect, useRef, useState, type FormEvent } from "react";
import { Eye, EyeOff, X } from "lucide-react";
import { use_api_client } from "@/app/api_client_context";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { use_auth } from "./auth_context";

export interface PasswordDialogProps {
  readonly open: boolean;
  readonly onClose: () => void;
  /** Opens straight on resetting this person's password, with no account picker. */
  readonly account?: { readonly email: string; readonly full_name: string };
  readonly onReset?: () => void;
}

export function PasswordDialog({ open, onClose, account, onReset }: PasswordDialogProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  const { user, logout } = use_auth();
  const client = use_api_client();
  const [pickedOther, setReset] = useState(false);
  const reset = pickedOther || account !== undefined;
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal();
  }, [open]);
  if (!client.change_password || !user) return null;
  const target = user.role === "RESTAURANT_ADMIN" ? "الموظف" :
    user.role === "PLATFORM_SUPER_ADMIN" ? "مدير المطعم" : null;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !client.change_password) return;
    const form = event.currentTarget;
    const values = new FormData(form);
    const next = String(values.get("next"));
    if (next.trim().length < 12) return setMessage("استخدم 12 حرفًا على الأقل.");
    if (next !== values.get("repeat")) return setMessage("كلمتا المرور غير متطابقتين.");
    if (next === values.get("current")) return setMessage("اختر كلمة مختلفة عن كلمتك الحالية.");
    setMessage("");
    setBusy(true);
    try {
      await client.change_password({
        current_password: String(values.get("current")), new_password: next,
        ...(reset ? { target_email: account?.email ?? String(values.get("email")).trim() } : {}),
      });
      form.reset();
      setVisible(false);
      if (account) {
        onReset?.();
        dialog.current?.close();
      } else if (reset) setMessage("تم التغيير. يمكن لصاحب الحساب الدخول بالكلمة الجديدة.");
      else {
        dialog.current?.close();
        await logout();
      }
    } catch (error) {
      setMessage((error as {status?: number}).status === 429
        ? "محاولات كثيرة. انتظر قليلًا ثم أعد المحاولة."
        : "تعذّر التغيير. تحقّق من كلمة مرورك والحساب المطلوب.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog ref={dialog} dir="rtl" aria-labelledby="password-title"
      className="m-auto w-[min(92vw,26rem)] rounded-2xl bg-[var(--color-bg-surface)] p-5 text-start text-[var(--color-text-primary)] shadow-xl backdrop:bg-black/50"
      onCancel={e => { if (busy) e.preventDefault(); }}
      onClose={() => {
        dialog.current?.querySelector("form")?.reset();
        setMessage(""); setReset(false); setVisible(false); onClose();
      }}>
      <div className="mb-4 flex items-center justify-between">
        <h2 id="password-title" className="text-lg font-bold">{account ? `كلمة مرور جديدة لحساب ${account.full_name}` : "تغيير كلمة المرور"}</h2>
        <button type="button" aria-label="إغلاق" className="grid size-11 place-items-center" disabled={busy}
          onClick={() => dialog.current?.close()}><X size={18} /></button>
      </div>
      {target && !account && <select aria-label="الحساب المطلوب" className="mb-4 min-h-11 w-full rounded-lg border bg-inherit px-2"
        disabled={busy} value={reset ? "other" : "self"} onChange={e => {
          setReset(e.target.value === "other"); setMessage(""); setVisible(false);
        }}>
        <option value="self">حسابي</option>
        <option value="other">إعادة تعيين كلمة مرور {target}</option>
      </select>}
      <form key={String(reset)} onSubmit={submit}>
        <fieldset className="grid gap-4 text-sm" disabled={busy}>
          {reset && !account && <label>بريد {target}<Input name="email" type="email" required dir="ltr" autoComplete="off" /></label>}
          <label>كلمة مرورك الحالية<Input name="current" type="password" dir="ltr" required autoComplete="current-password" /></label>
          <label>كلمة المرور الجديدة (12 حرفًا على الأقل)
            <Input name="next" type={visible ? "text" : "password"} dir="ltr" required maxLength={128} autoComplete="new-password" /></label>
          <label>تأكيد كلمة المرور الجديدة
            <Input name="repeat" type={visible ? "text" : "password"} dir="ltr" required maxLength={128} autoComplete="new-password" /></label>
          <button type="button" className="flex min-h-10 items-center gap-2" onClick={() => setVisible(!visible)}>
            {visible ? <EyeOff size={16} /> : <Eye size={16} />}{visible ? "إخفاء" : "إظهار"} كلمة المرور الجديدة
          </button>
          <p role="status">{message || "يتطلب التغيير تسجيل الدخول مجددًا للحساب المعدّل."}</p>
          <Button type="submit">{busy ? "جارٍ الحفظ…" : "حفظ كلمة المرور"}</Button>
        </fieldset>
      </form>
    </dialog>
  );
}
