import { useEffect, useState } from "react";
import type { ActOnDecisionRequest, ActionFeedItemDTO } from "@/api/api_types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ModalDialog } from "@/components/ui/modal_dialog";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";

export type DialogActionMode = "DISMISSED" | "SNOOZED";

export const DISMISS_REASON_OPTIONS: ReadonlyArray<{
  readonly value: NonNullable<ActOnDecisionRequest["dismiss_reason"]>;
  readonly labelAr: string;
}> = [
  { value: "WEAK_MARGIN", labelAr: "هامش ضعيف غير مجدٍ" },
  { value: "PARTNER_UNSUPPORTED", labelAr: "الشريك لا يدعم الإجراء حاليًا" },
  { value: "NOT_SUITABLE", labelAr: "غير مناسب لطبيعة المطعم حاليًا" },
  { value: "ALREADY_PLANNED", labelAr: "تم التخطيط له أو معالجته مسبقًا" },
  { value: "INSUFFICIENT_DATA", labelAr: "البيانات غير كافية لاتخاذ القرار" },
  { value: "OTHER", labelAr: "سبب آخر (مع ملاحظة)" },
];

export interface DecisionActionDialogProps {
  readonly item: ActionFeedItemDTO | null;
  readonly mode: DialogActionMode | null;
  readonly isPending: boolean;
  readonly onClose: () => void;
  readonly onSubmit: (payload: ActOnDecisionRequest) => void;
}

function defaultSnoozeLocal(): string {
  const future = new Date(Date.now() + 24 * 60 * 60 * 1000 + 3 * 60 * 60 * 1000);
  return future.toISOString().slice(0, 16);
}

/**
 * Human decision modal for dismissing (mandatory reason + 14..30 day cooldown)
 * or snoozing (future Asia/Aden timestamp) an Action Feed item (`IE-FDB-001/002`).
 */
export function DecisionActionDialog({
  item,
  mode,
  isPending,
  onClose,
  onSubmit,
}: DecisionActionDialogProps) {
  const [reason, setReason] =
    useState<NonNullable<ActOnDecisionRequest["dismiss_reason"]>>("NOT_SUITABLE");
  const [cooldownDays, setCooldownDays] = useState("14");
  const [snoozeLocal, setSnoozeLocal] = useState(defaultSnoozeLocal);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (item && mode) {
      setReason("NOT_SUITABLE");
      setCooldownDays("14");
      setSnoozeLocal(defaultSnoozeLocal());
      setNote("");
      setError(null);
    }
  }, [item?.id, mode]);

  const isOpen = Boolean(item && mode);

  const handleConfirm = () => {
    if (!item || !mode) return;
    if (mode === "DISMISSED") {
      const parsedDays = Number.parseInt(cooldownDays, 10);
      if (!Number.isInteger(parsedDays) || parsedDays < 14 || parsedDays > 30) {
        setError("مدة التهدئة يجب أن تكون عددًا صحيحًا بين 14 و30 يومًا.");
        return;
      }
      setError(null);
      onSubmit({
        to_status: "DISMISSED",
        dismiss_reason: reason,
        cooldown_days: parsedDays,
        note: note.trim() || null,
      });
      return;
    }

    if (!snoozeLocal.trim()) {
      setError("حدّد موعدًا مستقبليًا لتأجيل البطاقة.");
      return;
    }
    const iso = `${snoozeLocal.trim()}:00+03:00`;
    if (Date.parse(iso) <= Date.now()) {
      setError("يجب أن يكون موعد التأجيل في المستقبل بتوقيت صنعاء.");
      return;
    }
    setError(null);
    onSubmit({
      to_status: "SNOOZED",
      snoozed_until: iso,
      note: note.trim() || null,
    });
  };

  return (
    <ModalDialog
      open={isOpen}
      onOpenChange={(open) => {
        if (!open && !isPending) onClose();
      }}
      title={mode === "DISMISSED" ? "رفض التوصية وتفعيل فترة التهدئة" : "تأجيل التوصية مؤقتًا"}
      description={item?.title_ar ?? ""}
      footer={
        <>
          <Button type="button" variant="outline" size="sm" disabled={isPending} onClick={onClose}>
            إلغاء
          </Button>
          <Button
            type="button"
            variant={mode === "DISMISSED" ? "destructive" : "primary"}
            size="sm"
            isLoading={isPending}
            onClick={handleConfirm}
          >
            {mode === "DISMISSED" ? "تأكيد الرفض والتهدئة" : "تأكيد التأجيل"}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-xs">
        {mode === "DISMISSED" ? (
          <>
            <div className="space-y-1">
              <Label htmlFor="decision-dismiss-reason">سبب الرفض (إلزامي)</Label>
              <Select
                id="decision-dismiss-reason"
                value={reason}
                onChange={(e) =>
                  setReason(e.target.value as NonNullable<ActOnDecisionRequest["dismiss_reason"]>)
                }
              >
                {DISMISS_REASON_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.labelAr}
                  </option>
                ))}
              </Select>
            </div>
            <div className="space-y-1">
              <Label htmlFor="decision-cooldown-days">فترة التهدئة لمنع التكرار (14–30 يومًا)</Label>
              <Input
                id="decision-cooldown-days"
                dir="ltr"
                type="number"
                min={14}
                max={30}
                value={cooldownDays}
                onChange={(e) => setCooldownDays(e.target.value)}
                className="font-mono text-left"
              />
              <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
                تبقى البطاقة محجوبة طوال فترة التهدئة إلا إذا تغيرت الأدلة الفعلية جذريًا.
              </p>
            </div>
          </>
        ) : (
          <div className="space-y-1">
            <Label htmlFor="decision-snooze-until">مؤجلة حتى (بتوقيت صنعاء UTC+3)</Label>
            <Input
              id="decision-snooze-until"
              dir="ltr"
              type="datetime-local"
              value={snoozeLocal}
              onChange={(e) => setSnoozeLocal(e.target.value)}
              className="font-mono text-left"
            />
          </div>
        )}
        <div className="space-y-1">
          <Label htmlFor="decision-note">ملاحظة (اختياري)</Label>
          <Textarea
            id="decision-note"
            rows={2}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="توضيح إضافي يُحفظ في سجل التدقيق"
          />
        </div>
        {error ? (
          <p role="alert" className="m-0 font-semibold text-[var(--color-status-danger-fg)]">
            {error}
          </p>
        ) : null}
      </div>
    </ModalDialog>
  );
}
