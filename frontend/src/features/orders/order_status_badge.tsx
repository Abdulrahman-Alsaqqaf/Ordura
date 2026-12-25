import { AlertTriangle, GitCompareArrows } from "lucide-react";
import type { CanonicalOrderStatus } from "@/api/api_types";
import { Badge } from "@/components/ui/badge";
import { get_order_status_meta } from "@/features/orders/order_labels";

export interface OrderStatusBadgeProps {
  readonly status: CanonicalOrderStatus;
}

export function OrderStatusBadge({ status }: OrderStatusBadgeProps) {
  const meta = get_order_status_meta(status);
  return (
    <Badge variant={meta.badgeVariant} dot>
      {meta.labelAr}
    </Badge>
  );
}

export interface OrderFlagsBadgesProps {
  readonly hasQualityWarning: boolean;
  readonly statusConflict: boolean;
}

export function OrderFlagsBadges({
  hasQualityWarning,
  statusConflict,
}: OrderFlagsBadgesProps) {
  if (!hasQualityWarning && !statusConflict) {
    return null;
  }

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {hasQualityWarning ? (
        <Badge variant="warning" title="يوجد تنبيه جودة بيانات على هذا الطلب">
          <AlertTriangle className="h-3 w-3" aria-hidden="true" />
          تنبيه جودة
        </Badge>
      ) : null}
      {statusConflict ? (
        <Badge variant="danger" title="تم رصد تعارض في تسلسل حالات الطلب">
          <GitCompareArrows className="h-3 w-3" aria-hidden="true" />
          تعارض حالة
        </Badge>
      ) : null}
    </div>
  );
}
