import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { format_datetime_ar } from "@/lib/format_datetime";
import { PlatformSection, PLATFORM_CARD } from "./platform_section";
import { use_platform_audit_events } from "./use_platform_queries";

const ACTION_LABELS: Readonly<Record<string, string>> = {
  USER_LOGIN_SUCCESS: "تسجيل دخول",
  USER_LOGIN_FAILED: "محاولة دخول فاشلة",
  USER_LOGOUT: "تسجيل خروج",
  PASSWORD_CHANGE: "تغيير كلمة المرور",
  PASSWORD_RESET: "تعيين كلمة مرور جديدة",
  SALES_GOAL_SET: "تغيير هدف المبيعات",
  PASSWORD_RESET_REQUESTED: "طلب استعادة كلمة المرور",
  USER_CREATED: "إضافة مستخدم",
  USER_UPDATED: "تعديل بيانات مستخدم",
  USER_BRANCHES_ASSIGNED: "تحديد فروع مستخدم",
  PERMISSION_GRANTED: "منح صلاحية",
  PERMISSION_REVOKED: "سحب صلاحية",
  CATALOG_BASE_PRICE_UPDATED: "تعديل سعر صنف",
  CATALOG_BULK_PRICE_APPLIED: "تطبيق سعر على كل التطبيقات",
  CATALOG_PARTNER_OVERRIDE_UPDATED: "تعديل سعر خاص بتطبيق",
  CATALOG_AVAILABILITY_CHANGED: "تغيير توفر صنف",
  CATEGORY_CREATED: "إضافة قسم",
  CATEGORY_UPDATED: "تعديل قسم",
  PROMOTION_CREATED: "إضافة عرض",
  PROMOTION_UPDATED: "تعديل عرض",
  SETTLEMENT_CREATED: "إنشاء كشف مستحقات",
  SETTLEMENT_APPROVED: "اعتماد كشف مستحقات",
  SETTLEMENT_CANCELLED: "إلغاء كشف مستحقات",
  SETTLEMENT_PAYMENT_RECORDED: "تسجيل دفعة مستحقات",
  SETTLEMENT_AGREEMENT_CHANGED: "تعديل اتفاقية العمولة",
};

const STATUS: Readonly<Record<string, { label: string; variant: "success" | "danger" | "warning" }>> = {
  SUCCESS: { label: "تم", variant: "success" },
  FAILURE: { label: "فشل", variant: "danger" },
  WARNING: { label: "تنبيه", variant: "warning" },
};

export function PlatformAuditPage() {
  const query = use_platform_audit_events();
  const [onlyProblems, setOnlyProblems] = useState(false);
  return (
    <PlatformSection
      title="سجل الأمان"
      description="آخر 50 عملية مهمة في المنصة. السجل لا يمكن تعديله أو حذفه."
      query={query}
    >
      {(events) => {
        const shown = onlyProblems ? events.filter((event) => event.status !== "SUCCESS") : events;
        return (
          <>
            <label className="inline-flex min-h-11 cursor-pointer items-center gap-2 text-sm">
              <input type="checkbox" checked={onlyProblems} onChange={(event) => setOnlyProblems(event.target.checked)} />
              المحاولات الفاشلة والتنبيهات فقط
            </label>
            {shown.length === 0 ? (
              <p className="m-0 text-sm text-[var(--color-text-secondary)]">لا توجد عمليات لعرضها.</p>
            ) : (
              <ol className={`${PLATFORM_CARD} m-0 list-none divide-y divide-[var(--color-border-subtle)] !py-1`}>
                {shown.map((event) => {
                  const status = STATUS[event.status] ?? STATUS.WARNING!;
                  return (
                    <li key={event.id} className="flex items-center justify-between gap-3 py-3 text-sm">
                      <div className="min-w-0">
                        <p className="m-0 font-semibold text-[var(--color-text-primary)]">
                          {ACTION_LABELS[event.action] ?? "عملية إدارية"}
                        </p>
                        <p className="m-0 mt-0.5 text-xs text-[var(--color-text-secondary)]">
                          {event.restaurant_name ?? "إدارة المنصة"}، {format_datetime_ar(event.created_at)}
                        </p>
                      </div>
                      <Badge variant={status.variant} dot>
                        {status.label}
                      </Badge>
                    </li>
                  );
                })}
              </ol>
            )}
          </>
        );
      }}
    </PlatformSection>
  );
}
