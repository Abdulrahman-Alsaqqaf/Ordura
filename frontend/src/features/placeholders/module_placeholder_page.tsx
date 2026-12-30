import { AlertTriangle, Blocks, Eye } from "lucide-react";
import { EmptyState } from "@/components/feedback/empty_state";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { use_auth } from "@/features/auth/auth_context";
import { can_write_catalog } from "@/features/auth/role_utils";

export interface ModulePlaceholderPageProps {
  readonly titleAr: string;
  readonly descriptionAr: string;
  readonly phaseBadgeAr: string;
  readonly isCatalogModule?: boolean;
  readonly isFutureOutsideContract?: boolean;
}

/**
 * Clean F1 route boundary placeholder for upcoming slices (F2–F4) and deferred
 * future modules (/analytics, /forecasting).
 *
 * Strictly displays ZERO fake KPIs, ZERO synthetic charts, and invokes ZERO
 * unimplemented or F2+ endpoints during F1.
 */
export function ModulePlaceholderPage({
  titleAr,
  descriptionAr,
  phaseBadgeAr,
  isCatalogModule = false,
  isFutureOutsideContract = false,
}: ModulePlaceholderPageProps) {
  const { user } = use_auth();
  const isZeroBranchSupervisor =
    user?.role === "BRANCH_SUPERVISOR" && (user.assigned_branch_ids?.length ?? 0) === 0;
  const isCatalogReadOnly = isCatalogModule && user && !can_write_catalog(user.role);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-bold text-[var(--color-text-primary)]">{titleAr}</h1>
            <Badge variant={isFutureOutsideContract ? "neutral" : "brand"}>{phaseBadgeAr}</Badge>
            {isCatalogReadOnly ? (
              <Badge variant="info">
                <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                للقراءة فقط (مشرف فرع)
              </Badge>
            ) : null}
          </div>
          <p className="text-sm text-[var(--color-text-secondary)]">{descriptionAr}</p>
        </div>
      </div>

      {isZeroBranchSupervisor && !isFutureOutsideContract ? (
        <div
          role="status"
          className="flex items-start gap-3 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-4 text-sm text-[var(--color-status-warning-fg)]"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <p className="m-0 leading-relaxed">
            لا توجد فروع مسندة لحسابك حالياً. يرجى التواصل مع مدير المطعم لإسناد فرع واحد على الأقل
            لعرض بيانات الطلبات والمتاجر المرتبطة.
          </p>
        </div>
      ) : null}

      {isFutureOutsideContract ? (
        <EmptyState
          icon={<Blocks className="h-6 w-6" aria-hidden="true" />}
          title="وحدة مستقبلية مخططة"
          description="هذه الوحدة قيد التخطيط ولا تعرض أي مؤشرات أو أرقام قبل تفعيلها فعلياً."
        />
      ) : (
        <Card>
          <CardHeader>
            <CardTitle>المسار مفعّل ومحمي ضمن إطار التطبيق</CardTitle>
            <CardDescription>
              تم التحقق من الجلسة وصلاحيات الدور بنجاح. سيتم تفعيل محتوى هذه الشاشة وربط استعلاماتها
              في الشريحة المخصصة لها ضمن خطة التنفيذ التدريجية.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <p className="text-xs text-[var(--color-text-muted)]">
              المستأجر النشط:{" "}
              <strong className="text-[var(--color-text-primary)]">
                {user?.tenant_name ?? "—"}
              </strong>
            </p>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
