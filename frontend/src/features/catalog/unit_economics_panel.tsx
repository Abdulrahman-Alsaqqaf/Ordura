import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowUpLeft,
  Calculator,
  CheckCircle2,
  Percent,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";
import { useMemo, useState } from "react";
import { is_api_error } from "@/api/api_error";
import type {
  CreatePartnerCommissionTermRequest,
  ItemPartnerContributionDTO,
  UpsertCategoryMarginDefaultRequest,
  UpsertItemUnitEconomicsRequest,
} from "@/api/api_types";
import type { MenuCategoryDTO, MenuItemPricingDetailDTO } from "@/api/catalog_s5_types";
import { use_api_client } from "@/app/api_client_context";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { use_auth } from "@/features/auth/auth_context";
import { use_branches_query } from "@/features/orders/use_orders_queries";
import { cn } from "@/lib/cn";
import { format_datetime_ar } from "@/lib/format_datetime";
import { format_money } from "@/lib/format_money";

export interface UnitEconomicsPanelProps {
  readonly items: readonly MenuItemPricingDetailDTO[];
  readonly categories: readonly MenuCategoryDTO[];
  readonly onReviewPriceOverride: (menuItemId: string, integrationId: string) => void;
}

const COST_SOURCE_LABELS_AR: Record<string, string> = {
  ITEM_COST: "تكلفة الصنف",
  ITEM_MARGIN_OVERRIDE: "هامش صنف مخصّص",
  CATEGORY_DEFAULT_MARGIN: "هامش الفئة الافتراضي",
  UNAVAILABLE: "غير متاح",
};

const COMMISSION_SOURCE_LABELS_AR: Record<string, string> = {
  COMMISSION_TERMS: "شرط عمولة سارٍ",
  SETTLEMENT_AGREEMENT_FALLBACK: "اتفاق التسوية",
  UNAVAILABLE: "غير متاح",
};

const CALC_BASIS_LABELS_AR: Record<string, string> = {
  RESTAURANT_SALES_EXCL_DELIVERY: "مبيعات المطعم (دون التوصيل)",
  GROSS_INCLUDING_DELIVERY: "الإجمالي (التوصيل مستبعد على مستوى الصنف)",
  NET_AFTER_MERCHANT_DISCOUNT: "الصافي بعد خصم المطعم",
};

function pctStringToRateFraction(pctStr: string): string | null {
  const cleaned = pctStr.trim().replace("٫", ".");
  if (!/^\d{1,3}(\.\d{1,2})?$/.test(cleaned)) {
    return null;
  }
  const [wholePart = "0", fracPart = ""] = cleaned.split(".");
  const basisPoints =
    BigInt(wholePart) * 100n + BigInt(fracPart.padEnd(2, "0").slice(0, 2));
  if (basisPoints < 0n || basisPoints > 10000n) {
    return null;
  }
  const intRate = basisPoints / 10000n;
  const remRate = (basisPoints % 10000n).toString().padStart(4, "0");
  return `${intRate}.${remRate}`;
}

function nowAdenIsoInput(): string {
  const shifted = new Date(Date.now() + 3 * 60 * 60 * 1000);
  return shifted.toISOString().slice(0, 16);
}

/**
 * Lazy-loaded **Unit Economics & Margins** tab inside `/catalog/pricing` (`Slice M2a`).
 * - Strictly read-only for `BRANCH_SUPERVISOR`; writable strictly by `RESTAURANT_ADMIN`.
 * - Never renders for `CASHIER`.
 * - Never modifies `menu_items` or `menu_item_partner_prices` automatically; alerts only
 *   guide the manager to review `Price Override` on the Pricing tab.
 */
export function UnitEconomicsPanel({
  items,
  categories,
  onReviewPriceOverride,
}: UnitEconomicsPanelProps) {
  const { user } = use_auth();
  const client = use_api_client();
  const queryClient = useQueryClient();

  const isAdmin = user?.role === "RESTAURANT_ADMIN";
  const isAllowed = user?.role === "RESTAURANT_ADMIN" || user?.role === "BRANCH_SUPERVISOR";

  const [selectedBranchId, setSelectedBranchId] = useState("");
  const [feedback, setFeedback] = useState<{ tone: "success" | "error"; text: string } | null>(
    null,
  );

  // Item unit economics form
  const [itemId, setItemId] = useState(items[0]?.id ?? "");
  const [itemCost, setItemCost] = useState("");
  const [itemMarginOverride, setItemMarginOverride] = useState("");
  const [itemNotes, setItemNotes] = useState("");

  // Category default margin form
  const [catId, setCatId] = useState(categories[0]?.id ?? "");
  const [catMargin, setCatMargin] = useState("");
  const [catNotes, setCatNotes] = useState("");

  // Commission term form
  const [termIntegrationId, setTermIntegrationId] = useState("");
  const [termRatePct, setTermRatePct] = useState("15.00");
  const [termBasis, setTermBasis] = useState<
    CreatePartnerCommissionTermRequest["calculation_basis"]
  >("RESTAURANT_SALES_EXCL_DELIVERY");
  const [termFromLocal, setTermFromLocal] = useState(() => nowAdenIsoInput());
  const [termNotes, setTermNotes] = useState("");

  const branchesQuery = use_branches_query();
  const overviewKey = [
    "m2a-unit-economics",
    user?.tenant_id,
    user?.id,
    selectedBranchId || "all",
  ] as const;

  const overviewQuery = useQuery({
    queryKey: overviewKey,
    queryFn: ({ signal }) =>
      client.get_unit_economics_overview!(
        selectedBranchId ? { branch_id: selectedBranchId } : undefined,
        { signal },
      ),
    enabled: isAllowed && Boolean(client.get_unit_economics_overview),
    retry: false,
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["m2a-unit-economics"] });
  };

  const itemMutation = useMutation({
    mutationFn: (vars: { menuItemId: string; payload: UpsertItemUnitEconomicsRequest }) =>
      client.upsert_item_unit_economics!(vars.menuItemId, vars.payload),
    onSuccess: () => {
      invalidate();
      setFeedback({ tone: "success", text: "تم حفظ التكلفة/هامش الصنف التقديري وتحديث الحسابات." });
    },
    onError: (err) => {
      setFeedback({
        tone: "error",
        text: is_api_error(err) ? err.detail || "تعذّر حفظ اقتصاديات الصنف." : "تعذّر حفظ اقتصاديات الصنف.",
      });
    },
  });

  const categoryMutation = useMutation({
    mutationFn: (vars: { categoryId: string; payload: UpsertCategoryMarginDefaultRequest }) =>
      client.upsert_category_margin_default!(vars.categoryId, vars.payload),
    onSuccess: () => {
      invalidate();
      setFeedback({ tone: "success", text: "تم حفظ الهامش الافتراضي للفئة بنجاح." });
    },
    onError: (err) => {
      setFeedback({
        tone: "error",
        text: is_api_error(err) ? err.detail || "تعذّر حفظ هامش الفئة." : "تعذّر حفظ هامش الفئة.",
      });
    },
  });

  const commissionMutation = useMutation({
    mutationFn: (payload: CreatePartnerCommissionTermRequest) =>
      client.create_commission_term!(payload),
    onSuccess: () => {
      invalidate();
      setFeedback({ tone: "success", text: "تم حفظ شرط عمولة الشريك بتاريخ السريان الجديد." });
    },
    onError: (err) => {
      setFeedback({
        tone: "error",
        text: is_api_error(err) ? err.detail || "تعذّر إضافة شرط العمولة (تحقق من عدم تداخل التواريخ)." : "تعذّر إضافة شرط العمولة.",
      });
    },
  });

  const effectiveItemId = itemId || items[0]?.id || "";
  const effectiveCatId = catId || categories[0]?.id || "";
  const partnerOptions = overviewQuery.data?.partners ?? [];
  const effectiveIntegrationId = termIntegrationId || partnerOptions[0]?.integration_id || "";

  const sortedContributions = useMemo(() => {
    const rows = [...(overviewQuery.data?.contributions ?? [])];
    const rank: Record<string, number> = {
      NEGATIVE_MARGIN: 0,
      WEAK_MARGIN: 1,
      UNAVAILABLE: 2,
      HEALTHY: 3,
    };
    rows.sort((a, b) => (rank[a.alert_level] ?? 9) - (rank[b.alert_level] ?? 9));
    return rows;
  }, [overviewQuery.data?.contributions]);

  if (!isAllowed) {
    return (
      <Card data-testid="unit-economics-forbidden">
        <CardContent className="flex items-start gap-3 p-5 text-sm">
          <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-status-warning-fg)]" aria-hidden="true" />
          <p className="m-0 text-[var(--color-text-secondary)]">
            هذا القسم مخصص لمدير المطعم ومشرف الفرع فقط، ولا يُعرض لحساب الكاشير.
          </p>
        </CardContent>
      </Card>
    );
  }

  if (overviewQuery.isPending) {
    return (
      <div className="space-y-3" aria-busy="true">
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-44 w-full" />
      </div>
    );
  }

  if (overviewQuery.isError) {
    if (is_api_error(overviewQuery.error) && overviewQuery.error.status === 403) {
      return (
        <Card data-testid="unit-economics-forbidden">
          <CardContent className="flex items-start gap-3 p-5 text-sm">
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-[var(--color-status-warning-fg)]" aria-hidden="true" />
            <p className="m-0 text-[var(--color-text-secondary)]">
              لا تملك صلاحية الوصول إلى اقتصاديات الوحدة والهوامش لهذا الفرع.
            </p>
          </CardContent>
        </Card>
      );
    }
    return (
      <ErrorState
        title="تعذّر تحميل بيانات اقتصاديات الوحدة"
        description="تحقق من الاتصال ثم أعد المحاولة."
        onRetry={() => void overviewQuery.refetch()}
      />
    );
  }

  const data = overviewQuery.data;
  if (!data) {
    return (
      <EmptyState
        icon={<Calculator className="h-6 w-6" aria-hidden="true" />}
        title="لا توجد بيانات اقتصاديات وحدة"
        description="أضف أصنافًا وقنوات شركاء لبدء حساب المساهمة التقديرية."
      />
    );
  }

  const handleSaveItem = () => {
    if (!isAdmin || !effectiveItemId || !client.upsert_item_unit_economics) return;
    const cost = itemCost.trim() || null;
    const margin = itemMarginOverride.trim() || null;
    if (!cost && !margin) {
      setFeedback({ tone: "error", text: "أدخل تكلفة الصنف التقديرية أو نسبة هامش الصنف على الأقل." });
      return;
    }
    setFeedback(null);
    itemMutation.mutate({
      menuItemId: effectiveItemId,
      payload: {
        estimated_cost_yer: cost,
        margin_override_pct: margin,
        notes: itemNotes.trim() || null,
      },
    });
  };

  const handleSaveCategory = () => {
    if (!isAdmin || !effectiveCatId || !client.upsert_category_margin_default) return;
    const margin = catMargin.trim();
    if (!margin) {
      setFeedback({ tone: "error", text: "أدخل نسبة الهامش الافتراضي للفئة (بين 0.01 و99.99)." });
      return;
    }
    setFeedback(null);
    categoryMutation.mutate({
      categoryId: effectiveCatId,
      payload: {
        default_margin_pct: margin,
        notes: catNotes.trim() || null,
      },
    });
  };

  const handleSaveCommission = () => {
    if (!isAdmin || !effectiveIntegrationId || !client.create_commission_term) return;
    const rateFraction = pctStringToRateFraction(termRatePct);
    if (!rateFraction) {
      setFeedback({ tone: "error", text: "أدخل نسبة عمولة صحيحة بين 0.00 و100.00." });
      return;
    }
    const isoFrom = termFromLocal.trim() ? `${termFromLocal.trim()}:00+03:00` : new Date().toISOString();
    setFeedback(null);
    commissionMutation.mutate({
      integration_id: effectiveIntegrationId,
      commission_rate: rateFraction,
      calculation_basis: termBasis,
      effective_from: isoFrom,
      notes: termNotes.trim() || null,
    });
  };

  const renderAlertBadge = (row: ItemPartnerContributionDTO) => {
    if (row.alert_level === "NEGATIVE_MARGIN") {
      return (
        <Badge variant="danger" dot>
          هامش سالب
        </Badge>
      );
    }
    if (row.alert_level === "WEAK_MARGIN") {
      return (
        <Badge variant="warning" dot>
          هامش ضعيف
        </Badge>
      );
    }
    if (row.alert_level === "UNAVAILABLE") {
      return <Badge variant="neutral">غير متاح</Badge>;
    }
    return (
      <Badge variant="success" dot>
        سليم
      </Badge>
    );
  };

  return (
    <div className="space-y-4" data-testid="unit-economics-panel">
      {/* Permanent Estimation Disclaimer */}
      <div
        role="note"
        className="flex flex-wrap items-start justify-between gap-3 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] px-3.5 py-2.5 text-xs text-[var(--color-status-warning-fg)]"
      >
        <div className="flex items-start gap-2">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <div>
            <p className="m-0 font-bold">
              تقديرية لمساعدة القرار وليست ربحًا محاسبيًا نهائيًا
            </p>
            <p className="m-0 mt-0.5 leading-relaxed">{data.disclaimer_ar}</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {(branchesQuery.data ?? []).length > 0 ? (
            <Select
              aria-label="تصفية اقتصاديات الوحدة حسب الفرع"
              value={selectedBranchId}
              onChange={(e) => setSelectedBranchId(e.target.value)}
              className="h-8 text-xs"
            >
              <option value="">كل الفروع</option>
              {(branchesQuery.data ?? []).map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </Select>
          ) : null}
          <Button
            type="button"
            variant="outline"
            size="sm"
            isLoading={overviewQuery.isFetching}
            onClick={() => void overviewQuery.refetch()}
          >
            {!overviewQuery.isFetching ? <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> : null}
            تحديث
          </Button>
        </div>
      </div>

      {feedback ? (
        <div
          role={feedback.tone === "error" ? "alert" : "status"}
          className={cn(
            "flex items-center gap-2 rounded-[var(--primitive-radius-sm)] border px-3 py-2 text-xs font-medium",
            feedback.tone === "success"
              ? "border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]"
              : "border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]",
          )}
        >
          {feedback.tone === "success" ? (
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          ) : (
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
          )}
          <span>{feedback.text}</span>
        </div>
      ) : null}

      {/* Summary KPIs */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Card>
          <CardContent className="p-3">
            <p className="m-0 text-[11px] text-[var(--color-text-muted)]">إجمالي (صنف × شريك)</p>
            <p className="m-0 mt-1 text-lg font-bold tabular-nums">{data.summary.total_pairs}</p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3">
            <p className="m-0 text-[11px] text-[var(--color-text-muted)]">تقديري متاح</p>
            <p className="m-0 mt-1 text-lg font-bold tabular-nums text-[var(--color-text-brand)]">
              {data.summary.estimated_pairs}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3">
            <p className="m-0 text-[11px] text-[var(--color-text-muted)]">غير متاح (مدخل ناقص)</p>
            <p className="m-0 mt-1 text-lg font-bold tabular-nums text-[var(--color-text-secondary)]">
              {data.summary.unavailable_pairs}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3">
            <p className="m-0 text-[11px] text-[var(--color-text-muted)]">هامش سالب</p>
            <p className="m-0 mt-1 text-lg font-bold tabular-nums text-[var(--color-status-danger-fg)]">
              {data.summary.negative_margin_count}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="p-3">
            <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
              هامش ضعيف (&lt; {data.weak_margin_threshold_pct}%)
            </p>
            <p className="m-0 mt-1 text-lg font-bold tabular-nums text-[var(--color-status-warning-fg)]">
              {data.summary.weak_margin_count}
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Margin Alerts Panel (Read-only Price Override Suggestions) */}
      {data.alerts.length > 0 ? (
        <Card className="border-[var(--color-status-danger-border)]">
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-2 text-sm">
              <AlertTriangle className="h-4 w-4 text-[var(--color-status-danger-fg)]" aria-hidden="true" />
              تنبيهات الهامش السالب والضعيف ({data.alerts.length})
            </CardTitle>
            <CardDescription className="text-xs">
              اقتراحات قراءة فقط لمراجعة Price Override يدويًا — لا يُعدّل أي سعر تلقائيًا.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-2 text-xs">
            {data.alerts.map((alert) => (
              <div
                key={`${alert.menu_item_id}-${alert.integration_id}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-canvas)] p-2.5"
              >
                <div className="space-y-0.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Badge variant={alert.alert_level === "NEGATIVE_MARGIN" ? "danger" : "warning"} dot>
                      {alert.alert_level === "NEGATIVE_MARGIN" ? "هامش سالب" : "هامش ضعيف"}
                    </Badge>
                    <span className="text-[var(--color-text-primary)]">{alert.reason_ar}</span>
                  </div>
                  <p className="m-0 tabular-nums text-[11px] text-[var(--color-text-muted)]">
                    السعر الحالي: {format_money(alert.current_price_yer, { currency: "YER", fractionDigits: 3 })}
                    {alert.suggested_price_yer
                      ? ` · المقترح (هامش ${alert.target_margin_pct}%): ${format_money(alert.suggested_price_yer, { currency: "YER", fractionDigits: 3 })}`
                      : " · أدخل تكلفة الصنف المباشرة لحساب سعر مقترح دقيق"}
                  </p>
                </div>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => onReviewPriceOverride(alert.menu_item_id, alert.integration_id)}
                >
                  مراجعة Price Override
                  <ArrowUpLeft className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
              </div>
            ))}
          </CardContent>
        </Card>
      ) : null}

      {/* Admin Configuration Forms (Read-only notice for BRANCH_SUPERVISOR) */}
      {isAdmin ? (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          {/* Category Default Margin */}
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="flex items-center gap-1.5 text-sm">
                <Percent className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
                هامش الفئة الافتراضي
              </CardTitle>
              <CardDescription className="text-xs">يُستخدم عند غياب تكلفة/هامش خاص بالصنف.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 text-xs">
              <div className="space-y-1">
                <Label htmlFor="ue-cat-select">الفئة</Label>
                <Select
                  id="ue-cat-select"
                  value={effectiveCatId}
                  onChange={(e) => setCatId(e.target.value)}
                >
                  {categories.length === 0 ? (
                    <option value="">لا توجد فئات منظّمة</option>
                  ) : (
                    categories.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name_ar}
                      </option>
                    ))
                  )}
                </Select>
              </div>
              <div className="space-y-1">
                <Label htmlFor="ue-cat-margin">الهامش الافتراضي (%)</Label>
                <Input
                  id="ue-cat-margin"
                  dir="ltr"
                  placeholder="45.00"
                  value={catMargin}
                  onChange={(e) => setCatMargin(e.target.value)}
                  className="font-mono text-left"
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="ue-cat-notes">ملاحظة</Label>
                <Input
                  id="ue-cat-notes"
                  value={catNotes}
                  onChange={(e) => setCatNotes(e.target.value)}
                />
              </div>
              <Button
                type="button"
                size="sm"
                variant="primary"
                disabled={!effectiveCatId}
                isLoading={categoryMutation.isPending}
                onClick={handleSaveCategory}
              >
                حفظ هامش الفئة
              </Button>
            </CardContent>
          </Card>

          {/* Item Cost / Margin Override */}
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="flex items-center gap-1.5 text-sm">
                <Calculator className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
                تكلفة الصنف / تجاوز الهامش
              </CardTitle>
              <CardDescription className="text-xs">تُقدَّم تكلفة الصنف المباشرة على الهامش النِّسبي.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 text-xs">
              <div className="space-y-1">
                <Label htmlFor="ue-item-select">الصنف</Label>
                <Select
                  id="ue-item-select"
                  value={effectiveItemId}
                  onChange={(e) => setItemId(e.target.value)}
                >
                  {items.length === 0 ? (
                    <option value="">لا توجد أصناف</option>
                  ) : (
                    items.map((it) => (
                      <option key={it.id} value={it.id}>
                        {it.canonical_name_ar} ({it.internal_sku})
                      </option>
                    ))
                  )}
                </Select>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div className="space-y-1">
                  <Label htmlFor="ue-item-cost">التكلفة (ر.ي)</Label>
                  <Input
                    id="ue-item-cost"
                    dir="ltr"
                    placeholder="1800.000"
                    value={itemCost}
                    onChange={(e) => setItemCost(e.target.value)}
                    className="font-mono text-left"
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="ue-item-margin">هامش بديل (%)</Label>
                  <Input
                    id="ue-item-margin"
                    dir="ltr"
                    placeholder="40.00"
                    value={itemMarginOverride}
                    onChange={(e) => setItemMarginOverride(e.target.value)}
                    className="font-mono text-left"
                  />
                </div>
              </div>
              <div className="space-y-1">
                <Label htmlFor="ue-item-notes">ملاحظة</Label>
                <Input
                  id="ue-item-notes"
                  value={itemNotes}
                  onChange={(e) => setItemNotes(e.target.value)}
                />
              </div>
              <Button
                type="button"
                size="sm"
                variant="primary"
                disabled={!effectiveItemId}
                isLoading={itemMutation.isPending}
                onClick={handleSaveItem}
              >
                حفظ اقتصاديات الصنف
              </Button>
            </CardContent>
          </Card>

          {/* Commission Term */}
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="flex items-center gap-1.5 text-sm">
                <Percent className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
                إضافة شرط عمولة بتاريخ سريان
              </CardTitle>
              <CardDescription className="text-xs">يُغلق الشرط المفتوح السابق تلقائيًا عند بدء الجديد.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 text-xs">
              <div className="space-y-1">
                <Label htmlFor="ue-term-partner">الشريك</Label>
                <Select
                  id="ue-term-partner"
                  value={effectiveIntegrationId}
                  onChange={(e) => setTermIntegrationId(e.target.value)}
                >
                  {partnerOptions.map((p) => (
                    <option key={p.integration_id} value={p.integration_id}>
                      {p.source_name}
                    </option>
                  ))}
                </Select>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div className="space-y-1">
                  <Label htmlFor="ue-term-rate">النسبة (%)</Label>
                  <Input
                    id="ue-term-rate"
                    dir="ltr"
                    value={termRatePct}
                    onChange={(e) => setTermRatePct(e.target.value)}
                    className="font-mono text-left"
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="ue-term-from">ساري من (صنعاء)</Label>
                  <Input
                    id="ue-term-from"
                    dir="ltr"
                    type="datetime-local"
                    value={termFromLocal}
                    onChange={(e) => setTermFromLocal(e.target.value)}
                    className="font-mono text-left text-[11px]"
                  />
                </div>
              </div>
              <div className="space-y-1">
                <Label htmlFor="ue-term-basis">أساس الاحتساب</Label>
                <Select
                  id="ue-term-basis"
                  value={termBasis}
                  onChange={(e) =>
                    setTermBasis(
                      e.target.value as CreatePartnerCommissionTermRequest["calculation_basis"],
                    )
                  }
                >
                  <option value="RESTAURANT_SALES_EXCL_DELIVERY">مبيعات المطعم (دون التوصيل)</option>
                  <option value="NET_AFTER_MERCHANT_DISCOUNT">الصافي بعد خصم المطعم</option>
                  <option value="GROSS_INCLUDING_DELIVERY">الإجمالي (التوصيل مستبعد للصنف)</option>
                </Select>
              </div>
              <Input
                aria-label="ملاحظة شرط العمولة"
                placeholder="ملاحظة (اختياري)"
                value={termNotes}
                onChange={(e) => setTermNotes(e.target.value)}
              />
              <Button
                type="button"
                size="sm"
                variant="primary"
                disabled={!effectiveIntegrationId}
                isLoading={commissionMutation.isPending}
                onClick={handleSaveCommission}
              >
                حفظ شرط العمولة
              </Button>
            </CardContent>
          </Card>
        </div>
      ) : (
        <p className="m-0 rounded-[var(--primitive-radius-sm)] border border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] px-3 py-2 text-xs text-[var(--color-text-secondary)]">
          وضع القراءة فقط لمشرف الفرع — تعديل التكاليف والهوامش وشروط العمولات متاح لمدير المطعم فقط.
        </p>
      )}

      {/* Commission Terms History */}
      {data.commission_terms.length > 0 ? (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">سجل شروط عمولات الشركاء</CardTitle>
          </CardHeader>
          <CardContent className="overflow-x-auto p-0">
            <table className="w-full border-collapse text-start text-xs">
              <thead>
                <tr className="border-y border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] text-[var(--color-text-secondary)]">
                  <th className="px-3 py-2 text-start">الشريك</th>
                  <th className="px-3 py-2 text-start">النسبة</th>
                  <th className="px-3 py-2 text-start">أساس الاحتساب</th>
                  <th className="px-3 py-2 text-start">ساري من</th>
                  <th className="px-3 py-2 text-start">حتى</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-border-subtle)]">
                {data.commission_terms.map((t) => (
                  <tr key={t.id}>
                    <td className="px-3 py-2 font-medium">{t.source_name}</td>
                    <td className="px-3 py-2 tabular-nums">{t.commission_rate_pct}%</td>
                    <td className="px-3 py-2">{CALC_BASIS_LABELS_AR[t.calculation_basis] ?? t.calculation_basis}</td>
                    <td className="px-3 py-2 whitespace-nowrap">{format_datetime_ar(t.effective_from)}</td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      {t.effective_to ? format_datetime_ar(t.effective_to) : <Badge variant="success">مفتوح</Badge>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      ) : null}

      {/* Contribution Matrix Table (Item x Partner) */}
      <Card className="overflow-hidden">
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">جدول صافي المساهمة التقديرية (صنف × شريك)</CardTitle>
          <CardDescription className="text-xs">
            المعادلة: السعر الفعلي (دون التوصيل) − حصة الخصم − عمولة الشريك − التكلفة التقديرية.
          </CardDescription>
        </CardHeader>
        <CardContent className="p-0">
          {sortedContributions.length === 0 ? (
            <div className="p-5">
              <EmptyState
                icon={<Calculator className="h-6 w-6" aria-hidden="true" />}
                title="لا توجد أزواج أصناف وشركاء"
                description="فعّل أصنافًا واربط قنوات الشركاء لعرض جدول المساهمة."
              />
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-start text-xs">
                <thead>
                  <tr className="border-y border-[var(--color-border-subtle)] bg-[var(--color-bg-subtle)] text-[var(--color-text-secondary)]">
                    <th className="px-3 py-2.5 text-start">الصنف</th>
                    <th className="px-3 py-2.5 text-start">الشريك</th>
                    <th className="px-3 py-2.5 text-end">السعر الفعلي</th>
                    <th className="px-3 py-2.5 text-start">التكلفة / المصدر</th>
                    <th className="px-3 py-2.5 text-start">العمولة / المصدر</th>
                    <th className="px-3 py-2.5 text-end">المساهمة التقديرية</th>
                    <th className="px-3 py-2.5 text-start">الحالة / الإجراء</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--color-border-subtle)]">
                  {sortedContributions.map((row) => (
                    <tr
                      key={`${row.menu_item_id}-${row.integration_id}`}
                      className={cn(
                        row.alert_level === "NEGATIVE_MARGIN" && "bg-[var(--color-status-danger-bg)]/35",
                        row.alert_level === "WEAK_MARGIN" && "bg-[var(--color-status-warning-bg)]/35",
                      )}
                    >
                      <td className="px-3 py-2.5">
                        <p className="m-0 font-semibold">{row.canonical_name_ar}</p>
                        <p className="ltr-isolate m-0 font-mono text-[11px] text-[var(--color-text-muted)]">
                          {row.internal_sku}
                        </p>
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        <p className="m-0 font-medium">{row.source_name}</p>
                        <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
                          {row.price_source === "PARTNER_OVERRIDE" ? "سعر مخصص" : "السعر الأساسي"}
                        </p>
                      </td>
                      <td className="px-3 py-2.5 text-end font-semibold tabular-nums whitespace-nowrap">
                        {format_money(row.eligible_item_price_yer, {
                          currency: row.currency,
                          fractionDigits: 3,
                        })}
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        {row.estimated_cost_yer !== null ? (
                          <p className="m-0 tabular-nums">
                            {format_money(row.estimated_cost_yer, {
                              currency: row.currency,
                              fractionDigits: 3,
                            })}
                          </p>
                        ) : (
                          <span className="text-[var(--color-text-muted)]">—</span>
                        )}
                        <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
                          {COST_SOURCE_LABELS_AR[row.cost_source] ?? row.cost_source}
                        </p>
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        {row.commission_rate_pct !== null ? (
                          <p className="m-0 tabular-nums">
                            {row.commission_rate_pct}%
                            {row.allocated_partner_commission_yer !== null
                              ? ` (${format_money(row.allocated_partner_commission_yer, { currency: row.currency, fractionDigits: 3 })})`
                              : ""}
                          </p>
                        ) : (
                          <span className="text-[var(--color-text-muted)]">—</span>
                        )}
                        <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
                          {COMMISSION_SOURCE_LABELS_AR[row.commission_source] ?? row.commission_source}
                        </p>
                      </td>
                      <td className="px-3 py-2.5 text-end tabular-nums whitespace-nowrap">
                        {row.estimation_status === "ESTIMATED" && row.estimated_contribution_yer !== null ? (
                          <>
                            <p
                              className={cn(
                                "m-0 font-bold",
                                row.alert_level === "NEGATIVE_MARGIN" && "text-[var(--color-status-danger-fg)]",
                                row.alert_level === "WEAK_MARGIN" && "text-[var(--color-status-warning-fg)]",
                                row.alert_level === "HEALTHY" && "text-[var(--color-status-success-fg)]",
                              )}
                            >
                              {format_money(row.estimated_contribution_yer, {
                                currency: row.currency,
                                fractionDigits: 3,
                              })}
                            </p>
                            <p className="m-0 text-[11px] text-[var(--color-text-muted)]">
                              هامش {row.net_margin_pct}%
                            </p>
                          </>
                        ) : (
                          <Badge variant="neutral">غير متاح</Badge>
                        )}
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex flex-col items-start gap-1">
                          {renderAlertBadge(row)}
                          {row.missing_inputs.length > 0 ? (
                            <span className="text-[11px] text-[var(--color-text-muted)]">
                              ناقص: {row.missing_inputs.join("، ")}
                            </span>
                          ) : null}
                          {row.price_override_suggestion ? (
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              className="h-7 px-1.5 text-[11px] text-[var(--color-text-brand)]"
                              onClick={() =>
                                onReviewPriceOverride(row.menu_item_id, row.integration_id)
                              }
                            >
                              مراجعة Price Override
                            </Button>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
