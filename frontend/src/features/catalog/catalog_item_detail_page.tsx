import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  FileWarning,
  Pencil,
  Power,
  RefreshCw,
  ShieldAlert,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { is_api_error } from "@/api/api_error";
import type { MenuItemDTO } from "@/api/api_types";
import { DishPhoto } from "@/components/brand/dish_photo";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { can_write_catalog } from "@/features/auth/role_utils";
import {
  is_valid_catalog_uuid,
  safe_return_catalog_href,
} from "@/features/catalog/catalog_filters";
import { CatalogItemFormDialog } from "@/features/catalog/catalog_item_form_dialog";
import { CatalogItemToggleDialog } from "@/features/catalog/catalog_item_toggle_dialog";
import { use_catalog_item_detail_query } from "@/features/catalog/use_catalog_queries";
import { format_datetime_ar } from "@/lib/format_datetime";

function CatalogDetailSkeleton() {
  return (
    <div className="space-y-5" role="status" aria-label="جارٍ تحميل تفاصيل الصنف">
      <div className="space-y-2">
        <Skeleton className="h-7 w-64" />
        <Skeleton className="h-4 w-44" />
      </div>
      <div className="space-y-3 rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)] p-6">
        {Array.from({ length: 5 }).map((_, i) => (
          <Skeleton key={i} className="h-5 w-full" />
        ))}
      </div>
    </div>
  );
}

export function CatalogItemDetailPage() {
  const { user } = use_auth();
  const { menuItemId = "" } = useParams<{ menuItemId: string }>();
  const location = useLocation();
  const backToCatalogHref = safe_return_catalog_href(location.state);

  // Pre-flight UUID validation: invalid IDs result in ZERO API calls.
  const hasValidUuid = is_valid_catalog_uuid(menuItemId);
  const detailQuery = use_catalog_item_detail_query(menuItemId, hasValidUuid);
  const canWrite = Boolean(user && can_write_catalog(user.role));
  const isCatalogReadOnlySupervisor = Boolean(user && !can_write_catalog(user.role));

  const [editDialogOpen, setEditDialogOpen] = useState(false);
  const [toggleTarget, setToggleTarget] = useState<MenuItemDTO | null>(null);
  const [feedbackMessage, setFeedbackMessage] = useState<string | null>(null);

  useEffect(() => {
    setEditDialogOpen(false);
    setToggleTarget(null);
    setFeedbackMessage(null);
  }, [menuItemId]);

  if (!hasValidUuid) {
    return (
      <div className="space-y-4">
        <Button asChild variant="ghost" size="sm">
          <Link to={backToCatalogHref}>
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
            العودة إلى أصناف الكتالوج
          </Link>
        </Button>

        <div
          role="alert"
          className="flex flex-col items-center justify-center gap-3 rounded-[var(--comp-card-radius)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)]/45 px-6 py-10 text-center"
        >
          <FileWarning className="h-8 w-8 text-[var(--color-status-danger-fg)]" aria-hidden="true" />
          <div className="space-y-1">
            <h1 className="m-0 text-lg font-bold text-[var(--color-text-primary)]">
              معرّف الصنف غير صالح
            </h1>
            <p className="m-0 max-w-md text-sm text-[var(--color-text-secondary)]">
              رابط الصنف غير صالح أو غير مكتمل. يرجى العودة إلى قائمة الكتالوج والمحاولة مجدداً.
            </p>
          </div>
          <Button asChild variant="primary" size="sm">
            <Link to={backToCatalogHref}>
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
              العودة إلى أصناف الكتالوج
            </Link>
          </Button>
        </div>
      </div>
    );
  }

  if (detailQuery.isPending) {
    return (
      <div className="space-y-4">
        <Button asChild variant="ghost" size="sm">
          <Link to={backToCatalogHref}>
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
            العودة إلى أصناف الكتالوج
          </Link>
        </Button>
        <CatalogDetailSkeleton />
      </div>
    );
  }

  if (detailQuery.isError) {
    const status = is_api_error(detailQuery.error) ? detailQuery.error.status : null;
    const isForbidden = status === 403;
    const isNotFound = status === 404;
    const isValidation = status === 422;

    const titleAr = isForbidden
      ? "غير مصرّح بالوصول إلى هذا الصنف"
      : isNotFound
        ? "الصنف غير موجود"
        : isValidation
          ? "معرّف الصنف غير صالح"
          : "تعذّر تحميل تفاصيل الصنف";

    const descriptionAr = isForbidden
      ? "لا تملك صلاحية الوصول إلى بيانات هذا الصنف."
      : isNotFound
        ? "الصنف المطلوب غير موجود أو لا ينتمي إلى نطاق مطعمك الحالي."
        : isValidation
          ? "رابط الصنف غير صالح أو غير مكتمل. يرجى العودة إلى قائمة الكتالوج والمحاولة مجدداً."
          : is_api_error(detailQuery.error)
            ? detailQuery.error.userMessageAr
            : "حدث خطأ غير متوقع أثناء جلب تفاصيل الصنف.";

    return (
      <div className="space-y-4">
        <Button asChild variant="ghost" size="sm">
          <Link to={backToCatalogHref}>
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
            العودة إلى أصناف الكتالوج
          </Link>
        </Button>

        <div
          role="alert"
          className="flex flex-col items-center justify-center gap-3 rounded-[var(--comp-card-radius)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)]/45 px-6 py-10 text-center"
        >
          {isForbidden ? (
            <ShieldAlert className="h-8 w-8 text-[var(--color-status-danger-fg)]" aria-hidden="true" />
          ) : isNotFound || isValidation ? (
            <FileWarning className="h-8 w-8 text-[var(--color-status-danger-fg)]" aria-hidden="true" />
          ) : (
            <AlertCircle className="h-8 w-8 text-[var(--color-status-danger-fg)]" aria-hidden="true" />
          )}
          <div className="space-y-1">
            <h1 className="m-0 text-lg font-bold text-[var(--color-text-primary)]">{titleAr}</h1>
            <p className="m-0 max-w-md text-sm text-[var(--color-text-secondary)]">
              {descriptionAr}
            </p>
          </div>
          <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
            <Button asChild variant="primary" size="sm">
              <Link to={backToCatalogHref}>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
                العودة إلى أصناف الكتالوج
              </Link>
            </Button>
            {!isForbidden && !isNotFound && !isValidation ? (
              <Button
                variant="outline"
                size="sm"
                isLoading={detailQuery.isFetching}
                onClick={() => void detailQuery.refetch()}
              >
                {!detailQuery.isFetching ? (
                  <RefreshCw className="h-4 w-4" aria-hidden="true" />
                ) : null}
                إعادة المحاولة
              </Button>
            ) : null}
          </div>
        </div>
      </div>
    );
  }

  const item = detailQuery.data;

  return (
    <div className="space-y-5">
      {/* Top Back Navigation */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Button asChild variant="ghost" size="sm">
          <Link to={backToCatalogHref}>
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
            العودة إلى أصناف الكتالوج
          </Link>
        </Button>

        <Button
          variant="ghost"
          size="sm"
          isLoading={detailQuery.isFetching}
          onClick={() => void detailQuery.refetch()}
          className="text-[var(--color-text-secondary)]"
        >
          {!detailQuery.isFetching ? (
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          ) : null}
          {detailQuery.isFetching ? "جارٍ التحديث..." : "تحديث"}
        </Button>
      </div>

      {/* Mutation Success Feedback Banner */}
      {feedbackMessage ? (
        <div
          role="status"
          aria-live="polite"
          className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-md)] border border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] px-4 py-3 text-xs font-medium text-[var(--color-status-success-fg)]"
        >
          <span className="inline-flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            {feedbackMessage}
          </span>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="إغلاق الإشعار"
            onClick={() => setFeedbackMessage(null)}
            className="h-7 px-2 text-current"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
      ) : null}

      {/* Clean Item Header */}
      <header className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <DishPhoto name={item.canonical_name_ar} className="h-28 w-28" />
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="m-0 break-words text-2xl font-bold leading-snug text-[var(--color-text-primary)]">
              {item.canonical_name_ar}
            </h1>
            <Badge variant={item.is_active ? "success" : "neutral"} dot>
              {item.is_active ? "نشط" : "غير نشط"}
            </Badge>
          </div>
          {item.canonical_name_en ? (
            <p className="m-0 text-sm text-[var(--color-text-secondary)]">
              <span className="ltr-isolate">{item.canonical_name_en}</span>
            </p>
          ) : null}
          {isCatalogReadOnlySupervisor ? (
            <p className="m-0 text-xs text-[var(--color-text-muted)]">
              للقراءة فقط (مشرف فرع)
            </p>
          ) : null}
        </div>

        {canWrite ? (
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setEditDialogOpen(true)}
            >
              <Pencil className="h-4 w-4" aria-hidden="true" />
              تعديل الصنف
            </Button>
            <Button
              type="button"
              variant={item.is_active ? "outline" : "primary"}
              size="sm"
              onClick={() => setToggleTarget(item)}
            >
              <Power className="h-4 w-4" aria-hidden="true" />
              {item.is_active ? "إيقاف الصنف" : "تفعيل الصنف"}
            </Button>
          </div>
        ) : null}
      </header>

      {/* Clean Single Surface for all 8 MenuItemDTO Fields */}
      <section
        aria-label="بيانات الصنف الموحد"
        className="rounded-[var(--comp-card-radius)] border border-[var(--color-border-subtle)] bg-[var(--comp-card-bg)] px-5 py-2 shadow-[var(--elevation-surface)] sm:px-6"
      >
        <dl className="m-0 divide-y divide-[var(--color-border-subtle)] text-sm">
          <div className="grid grid-cols-1 gap-1 py-3.5 sm:grid-cols-3 sm:gap-4">
            <dt className="text-[var(--color-text-muted)]">الاسم الموحّد (بالعربية)</dt>
            <dd className="m-0 break-words font-semibold text-[var(--color-text-primary)] sm:col-span-2">
              {item.canonical_name_ar}
            </dd>
          </div>

          <div className="grid grid-cols-1 gap-1 py-3.5 sm:grid-cols-3 sm:gap-4">
            <dt className="text-[var(--color-text-muted)]">الاسم الموحّد (بالإنجليزية)</dt>
            <dd className="m-0 break-words text-[var(--color-text-primary)] sm:col-span-2">
              {item.canonical_name_en ? (
                <span className="ltr-isolate">{item.canonical_name_en}</span>
              ) : (
                <span className="text-[var(--color-text-muted)]">غير محدد</span>
              )}
            </dd>
          </div>

          <div className="grid grid-cols-1 gap-1 py-3.5 sm:grid-cols-3 sm:gap-4">
            <dt className="text-[var(--color-text-muted)]">رمز الصنف الداخلي (SKU)</dt>
            <dd className="m-0 break-all font-mono font-semibold text-[var(--color-text-primary)] sm:col-span-2">
              <span className="ltr-isolate">{item.internal_sku}</span>
            </dd>
          </div>

          <div className="grid grid-cols-1 gap-1 py-3.5 sm:grid-cols-3 sm:gap-4">
            <dt className="text-[var(--color-text-muted)]">التصنيف</dt>
            <dd className="m-0 sm:col-span-2">
              {item.category ? (
                <Link
                  to={`/catalog/items?category=${encodeURIComponent(item.category)}`}
                  className="font-medium text-[var(--color-text-brand)] hover:underline"
                >
                  {item.category}
                </Link>
              ) : (
                <span className="text-[var(--color-text-muted)]">غير مصنّف</span>
              )}
            </dd>
          </div>

          <div className="grid grid-cols-1 gap-1 py-3.5 sm:grid-cols-3 sm:gap-4">
            <dt className="text-[var(--color-text-muted)]">حالة التفعيل</dt>
            <dd className="m-0 sm:col-span-2">
              <Badge variant={item.is_active ? "success" : "neutral"} dot>
                {item.is_active ? "نشط" : "غير نشط"}
              </Badge>
            </dd>
          </div>

          <div className="grid grid-cols-1 gap-1 py-3.5 sm:grid-cols-3 sm:gap-4">
            <dt className="text-[var(--color-text-muted)]">المعرّف المرجعي للصنف</dt>
            <dd className="m-0 break-all font-mono text-xs text-[var(--color-text-secondary)] sm:col-span-2">
              <span className="ltr-isolate">{item.id}</span>
            </dd>
          </div>

          <div className="grid grid-cols-1 gap-1 py-3.5 sm:grid-cols-3 sm:gap-4">
            <dt className="text-[var(--color-text-muted)]">تاريخ الإنشاء</dt>
            <dd className="m-0 tabular-nums text-[var(--color-text-secondary)] sm:col-span-2">
              {format_datetime_ar(item.created_at)}
            </dd>
          </div>

          <div className="grid grid-cols-1 gap-1 py-3.5 sm:grid-cols-3 sm:gap-4">
            <dt className="text-[var(--color-text-muted)]">آخر تحديث</dt>
            <dd className="m-0 tabular-nums text-[var(--color-text-secondary)] sm:col-span-2">
              {format_datetime_ar(item.updated_at)}
            </dd>
          </div>
        </dl>
      </section>

      {canWrite ? (
        <>
          <CatalogItemFormDialog
            open={editDialogOpen}
            mode="edit"
            item={item}
            onOpenChange={setEditDialogOpen}
            onSuccess={(updated) => {
              setFeedbackMessage(`تم تحديث بيانات الصنف «${updated.canonical_name_ar}» بنجاح.`);
            }}
          />
          <CatalogItemToggleDialog
            item={toggleTarget}
            onOpenChange={(nextOpen) => {
              if (!nextOpen) {
                setToggleTarget(null);
              }
            }}
            onSuccess={(updated) => {
              setFeedbackMessage(
                updated.is_active
                  ? `تم تفعيل الصنف «${updated.canonical_name_ar}» بنجاح.`
                  : `تم إيقاف الصنف «${updated.canonical_name_ar}» بنجاح.`,
              );
            }}
          />
        </>
      ) : null}
    </div>
  );
}
