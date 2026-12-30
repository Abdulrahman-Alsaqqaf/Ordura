"""
ORDURA Explainable Anomaly Detection, Operational Disruption & Silent Out-of-Stock Service
(`Slice M2b` — `ORD-IE-REQ-001 v0.3`: `IE-AN-001`, `IE-AN-002`, `IE-CAT-002`).

Design & Safety Guardrails:
- Pure explainable statistical rules (`Rolling Z-Score` and `IQR`) — ZERO LLM, ZERO Isolation Forest.
- Explicit minimum baseline sample guard (`>= 8` comparable observations) to suppress low-sample noise.
- Silent Out-of-Stock (`IE-CAT-002`) strictly frames findings as a *potential visibility/availability/mapping
  issue at the partner* (`احتمال مشكلة ظهور/توفر/ربط لدى الشريك`) — NEVER asserts confirmed physical
  stockout and NEVER mutates `is_available`.
- Outbox disruption check summarizes ONLY aggregate delayed/failed counts and links directly to
  `/catalog/sync` without duplicating technical Outbox traces or payloads.
- Zero PII, zero raw payloads, zero bare `assert` statements (`python -O` safe).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import math
import statistics
from typing import Literal, Optional, Sequence
import uuid

MIN_BASELINE_SAMPLES: int = 8
Z_SCORE_THRESHOLD: float = 2.5
IQR_MULTIPLIER: float = 1.5
CONSTANT_SERIES_REL_DIFF_THRESHOLD: float = 0.5

MIN_CANCEL_CURRENT_ORDERS: int = 10
CANCEL_SPIKE_MIN_ABS_DELTA: float = 0.15

MIN_PARTNER_ACTIVE_DAYS_FOR_STALL: int = 5
PARTNER_STALL_MIN_AVG_ORDERS: float = 1.0
PARTNER_STALL_MIN_OTHER_BRANCH_ORDERS: int = 3

OUTBOX_DELAY_MINUTES: int = 15
OUTBOX_MIN_DELAYED_FOR_ALERT: int = 3

MIN_ACCEPT_LATENCY_SAMPLES: int = 8
LATENCY_SPIKE_MIN_ABS_DELTA_SEC: float = 120.0

SILENT_OOS_MIN_BASELINE_SAMPLES: int = 8
SILENT_OOS_MIN_BASELINE_AVG_QTY: float = 1.0
SILENT_OOS_MIN_PARTNER_ACTIVE_ORDERS: int = 3
SILENT_OOS_MIN_OTHER_PARTNER_QTY: int = 2

AnomalyDirection = Literal["SPIKE", "DROP", "NORMAL", "INSUFFICIENT_DATA"]


@dataclass(frozen=True)
class AnomalyCheckResult:
    is_anomaly: bool
    direction: AnomalyDirection
    method_triggered: Optional[str]
    current_value: float
    baseline_mean: Optional[float]
    baseline_std: Optional[float]
    z_score: Optional[float]
    q1: Optional[float]
    q3: Optional[float]
    iqr: Optional[float]
    lower_bound: Optional[float]
    upper_bound: Optional[float]
    sample_count: int
    severity_score: float
    explanation_ar: str


@dataclass(frozen=True)
class DetectedActionSignal:
    decision_type: str
    source_type: str
    fingerprint_key: str
    evidence_hash: str
    priority_score: float
    title_ar: str
    summary_ar: str
    reason_ar: str
    expected_impact_ar: str
    target_route: str
    target_entity_type: Optional[str] = None
    target_entity_id: Optional[uuid.UUID] = None
    integration_id: Optional[uuid.UUID] = None
    payload_json: dict[str, object] | None = None


def compute_evidence_hash(*parts: object) -> str:
    """Deterministic SHA-256 hash over material evidence values only (for cooldown gating)."""
    raw = "|".join(str(p) for p in parts).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def _percentile_linear(sorted_values: Sequence[float], q: float) -> float:
    n = len(sorted_values)
    if n == 0:
        return 0.0
    if n == 1:
        return sorted_values[0]
    pos = (n - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_values[lo]
    weight = pos - lo
    return sorted_values[lo] * (1.0 - weight) + sorted_values[hi] * weight


def evaluate_statistical_anomaly(
    *,
    current_value: float,
    baseline_values: Sequence[float],
    metric_label_ar: str,
    unit_ar: str = "",
    min_samples: int = MIN_BASELINE_SAMPLES,
    z_threshold: float = Z_SCORE_THRESHOLD,
    iqr_multiplier: float = IQR_MULTIPLIER,
) -> AnomalyCheckResult:
    """
    Explains anomalies using Rolling Z-Score AND Tukey IQR fences (`IE-AN-001`).
    Safely abstains (`INSUFFICIENT_DATA`) when baseline observations < `min_samples`.
    Handles constant-baseline series (`std == 0`, `iqr == 0`) without false alarms or division by zero.
    """
    sample_count = len(baseline_values)
    if sample_count < min_samples:
        return AnomalyCheckResult(
            is_anomaly=False,
            direction="INSUFFICIENT_DATA",
            method_triggered=None,
            current_value=round(current_value, 4),
            baseline_mean=None,
            baseline_std=None,
            z_score=None,
            q1=None,
            q3=None,
            iqr=None,
            lower_bound=None,
            upper_bound=None,
            sample_count=sample_count,
            severity_score=0.0,
            explanation_ar=(
                f"لا توجد بيانات كافية لتقييم {metric_label_ar} "
                f"({sample_count} من أصل حد أدنى {min_samples} نقاط مقارنة)."
            ),
        )

    vals = [float(v) for v in baseline_values]
    mean = statistics.fmean(vals)
    std = statistics.pstdev(vals)
    sorted_vals = sorted(vals)
    q1 = _percentile_linear(sorted_vals, 0.25)
    q3 = _percentile_linear(sorted_vals, 0.75)
    iqr = q3 - q1
    lower = q1 - iqr_multiplier * iqr
    upper = q3 + iqr_multiplier * iqr

    unit_suffix = f" {unit_ar}" if unit_ar else ""

    if std == 0.0:
        if current_value == mean:
            return AnomalyCheckResult(
                is_anomaly=False,
                direction="NORMAL",
                method_triggered=None,
                current_value=round(current_value, 4),
                baseline_mean=round(mean, 4),
                baseline_std=0.0,
                z_score=0.0,
                q1=round(q1, 4),
                q3=round(q3, 4),
                iqr=0.0,
                lower_bound=round(lower, 4),
                upper_bound=round(upper, 4),
                sample_count=sample_count,
                severity_score=0.0,
                explanation_ar=f"{metric_label_ar} مستقر عند خط الأساس المرجعي ({mean:.1f}{unit_suffix}).",
            )
        rel_diff = abs(current_value - mean) / max(1.0, abs(mean))
        if rel_diff >= CONSTANT_SERIES_REL_DIFF_THRESHOLD:
            direction: AnomalyDirection = "SPIKE" if current_value > mean else "DROP"
            severity = min(95.0, round(60.0 + min(35.0, rel_diff * 35.0), 2))
            dir_ar = "ارتفاع مفاجئ" if direction == "SPIKE" else "انخفاض مفاجئ"
            return AnomalyCheckResult(
                is_anomaly=True,
                direction=direction,
                method_triggered="CONSTANT_BASELINE_SHIFT",
                current_value=round(current_value, 4),
                baseline_mean=round(mean, 4),
                baseline_std=0.0,
                z_score=None,
                q1=round(q1, 4),
                q3=round(q3, 4),
                iqr=0.0,
                lower_bound=round(lower, 4),
                upper_bound=round(upper, 4),
                sample_count=sample_count,
                severity_score=severity,
                explanation_ar=(
                    f"{dir_ar} في {metric_label_ar}: القيمة الحالية {current_value:.1f}{unit_suffix} "
                    f"مقابل خط أساس ثابت {mean:.1f}{unit_suffix} (فرق {rel_diff * 100:.0f}% عبر {sample_count} فترة مقارنة)."
                ),
            )
        return AnomalyCheckResult(
            is_anomaly=False,
            direction="NORMAL",
            method_triggered=None,
            current_value=round(current_value, 4),
            baseline_mean=round(mean, 4),
            baseline_std=0.0,
            z_score=0.0,
            q1=round(q1, 4),
            q3=round(q3, 4),
            iqr=0.0,
            lower_bound=round(lower, 4),
            upper_bound=round(upper, 4),
            sample_count=sample_count,
            severity_score=0.0,
            explanation_ar=f"{metric_label_ar} ضمن النطاق القريب من خط الأساس ({mean:.1f}{unit_suffix}).",
        )

    z_score = (current_value - mean) / std
    z_flag = abs(z_score) >= z_threshold
    iqr_flag = (iqr > 0.0) and (current_value < lower or current_value > upper)

    if not z_flag and not iqr_flag:
        return AnomalyCheckResult(
            is_anomaly=False,
            direction="NORMAL",
            method_triggered=None,
            current_value=round(current_value, 4),
            baseline_mean=round(mean, 4),
            baseline_std=round(std, 4),
            z_score=round(z_score, 3),
            q1=round(q1, 4),
            q3=round(q3, 4),
            iqr=round(iqr, 4),
            lower_bound=round(lower, 4),
            upper_bound=round(upper, 4),
            sample_count=sample_count,
            severity_score=0.0,
            explanation_ar=(
                f"{metric_label_ar} طبيعي ({current_value:.1f}{unit_suffix} ضمن المدى المرجعي "
                f"{lower:.1f}–{upper:.1f}{unit_suffix}، Z={z_score:.2f})."
            ),
        )

    direction = "SPIKE" if current_value > mean else "DROP"
    methods = []
    if z_flag:
        methods.append("Z_SCORE")
    if iqr_flag:
        methods.append("IQR")
    method_str = "+".join(methods)
    severity = min(98.0, round(60.0 + min(38.0, abs(z_score) * 10.0), 2))
    dir_ar = "ارتفاع غير معتاد" if direction == "SPIKE" else "هبوط غير معتاد"
    explanation = (
        f"{dir_ar} في {metric_label_ar}: القيمة الحالية {current_value:.1f}{unit_suffix} "
        f"مقابل متوسط مرجعي {mean:.1f}{unit_suffix} (انحراف معياري {std:.1f}، Z={z_score:+.2f}، "
        f"مدى IQR: {lower:.1f}–{upper:.1f}{unit_suffix} عبر {sample_count} فترة مماثلة)."
    )
    return AnomalyCheckResult(
        is_anomaly=True,
        direction=direction,
        method_triggered=method_str,
        current_value=round(current_value, 4),
        baseline_mean=round(mean, 4),
        baseline_std=round(std, 4),
        z_score=round(z_score, 3),
        q1=round(q1, 4),
        q3=round(q3, 4),
        iqr=round(iqr, 4),
        lower_bound=round(lower, 4),
        upper_bound=round(upper, 4),
        sample_count=sample_count,
        severity_score=severity,
        explanation_ar=explanation,
    )


def detect_partner_flow_stall(
    *,
    branch_id: uuid.UUID,
    integration_id: uuid.UUID,
    partner_name: str,
    window_label_ar: str,
    current_partner_orders: int,
    baseline_partner_counts: Sequence[float],
    baseline_active_days: int,
    other_branch_orders_in_window: int,
) -> Optional[DetectedActionSignal]:
    """Operational disruption #1 (`IE-AN-002`): partner order flow stalled during active window."""
    if (
        current_partner_orders > 0
        or baseline_active_days < MIN_PARTNER_ACTIVE_DAYS_FOR_STALL
        or len(baseline_partner_counts) < MIN_BASELINE_SAMPLES
        or other_branch_orders_in_window < PARTNER_STALL_MIN_OTHER_BRANCH_ORDERS
    ):
        return None
    avg_orders = statistics.fmean(baseline_partner_counts)
    if avg_orders < PARTNER_STALL_MIN_AVG_ORDERS:
        return None
    ev_bucket = f"{int(round(avg_orders))}:{other_branch_orders_in_window > 0}"
    return DetectedActionSignal(
        decision_type="OPERATIONAL_DISRUPTION",
        source_type="ANOMALY_DETECTOR",
        fingerprint_key=f"disruption:stall:{branch_id}:{integration_id}",
        evidence_hash=compute_evidence_hash("stall", branch_id, integration_id, window_label_ar, ev_bucket),
        priority_score=min(96.0, round(78.0 + min(18.0, avg_orders * 2.0), 2)),
        title_ar=f"توقف مؤقت محتمل لتدفق طلبات {partner_name}",
        summary_ar=(
            f"لم تُسجّل طلبات عبر {partner_name} خلال {window_label_ar} "
            f"رغم استقبال الفرع {other_branch_orders_in_window} طلبات من قنوات أخرى."
        ),
        reason_ar=(
            f"معتاد الشريك {partner_name} في نافذة مماثلة هو {avg_orders:.1f} طلب/فترة "
            f"({baseline_active_days} أيام نشطة)، بينما المسجّل حاليًا 0 طلب."
        ),
        expected_impact_ar="التحقق من حالة استقبال المتجر لدى الشريك قد يعيد تدفق الطلبات المتوقفة.",
        target_route="/integrations",
        target_entity_type="INTEGRATION",
        target_entity_id=integration_id,
        integration_id=integration_id,
        payload_json={
            "indicator": "PARTNER_FLOW_STALL",
            "window_label_ar": window_label_ar,
            "baseline_avg_orders": round(avg_orders, 2),
            "other_branch_orders": other_branch_orders_in_window,
        },
    )


def detect_cancellation_spike(
    *,
    branch_id: uuid.UUID,
    integration_id: Optional[uuid.UUID],
    scope_label_ar: str,
    current_total_orders: int,
    current_cancelled_orders: int,
    baseline_cancel_rates: Sequence[float],
) -> Optional[DetectedActionSignal]:
    """Operational disruption #2 (`IE-AN-002`): sudden spike in cancellation rate vs baseline."""
    if current_total_orders < MIN_CANCEL_CURRENT_ORDERS:
        return None
    current_rate = current_cancelled_orders / float(current_total_orders)
    check = evaluate_statistical_anomaly(
        current_value=current_rate * 100.0,
        baseline_values=[r * 100.0 for r in baseline_cancel_rates],
        metric_label_ar=f"نسبة الإلغاء ({scope_label_ar})",
        unit_ar="%",
    )
    if not check.is_anomaly or check.direction != "SPIKE" or check.baseline_mean is None:
        return None
    abs_delta = current_rate - (check.baseline_mean / 100.0)
    if abs_delta < CANCEL_SPIKE_MIN_ABS_DELTA:
        return None
    rate_bucket = int(round(current_rate * 20.0))  # 5% bucket prevents trivial jitter reopens
    return DetectedActionSignal(
        decision_type="OPERATIONAL_DISRUPTION",
        source_type="ANOMALY_DETECTOR",
        fingerprint_key=f"disruption:cancel:{branch_id}:{integration_id or 'all'}",
        evidence_hash=compute_evidence_hash("cancel", branch_id, integration_id, rate_bucket),
        priority_score=max(72.0, check.severity_score),
        title_ar=f"ارتفاع مفاجئ في نسبة الإلغاء — {scope_label_ar}",
        summary_ar=(
            f"بلغت نسبة الإلغاء {current_rate * 100:.1f}% ({current_cancelled_orders}/{current_total_orders}) "
            f"مقابل متوسط مرجعي {check.baseline_mean:.1f}%."
        ),
        reason_ar=check.explanation_ar,
        expected_impact_ar="مراجعة أسباب الرفض أو التأخير تساعد في تقليل الفاقد وتحسين جودة القناة.",
        target_route="/orders",
        target_entity_type="INTEGRATION" if integration_id else "BRANCH",
        target_entity_id=integration_id or branch_id,
        integration_id=integration_id,
        payload_json={
            "indicator": "CANCELLATION_SPIKE",
            "current_rate_pct": round(current_rate * 100.0, 2),
            "baseline_mean_pct": check.baseline_mean,
            "z_score": check.z_score,
        },
    )


def detect_outbox_backlog_signal(
    *,
    branch_id: uuid.UUID,
    failed_count: int,
    delayed_retrying_or_pending_count: int,
    oldest_age_minutes: Optional[int],
) -> Optional[DetectedActionSignal]:
    """
    Operational disruption #3 (`IE-AN-002`): delayed/failed Outbox backlog summary ONLY.
    Directs strictly to `/catalog/sync` without duplicating technical Outbox details.
    """
    if failed_count <= 0 and delayed_retrying_or_pending_count < OUTBOX_MIN_DELAYED_FOR_ALERT:
        return None
    total_affected = failed_count + delayed_retrying_or_pending_count
    age_text = f" (أقدم حدث منذ {oldest_age_minutes} دقيقة)" if oldest_age_minutes is not None else ""
    priority = min(95.0, round(70.0 + min(25.0, failed_count * 5.0 + delayed_retrying_or_pending_count * 1.5), 2))
    return DetectedActionSignal(
        decision_type="OPERATIONAL_DISRUPTION",
        source_type="OUTBOX_MONITOR",
        fingerprint_key=f"disruption:outbox:{branch_id}",
        evidence_hash=compute_evidence_hash("outbox", branch_id, failed_count > 0, total_affected // 3),
        priority_score=priority,
        title_ar="تراكم تحديثات مزامنة بانتظار المراجعة",
        summary_ar=(
            f"يوجد {failed_count} حدث فاشل و{delayed_retrying_or_pending_count} حدث متأخر في طابور المزامنة"
            f"{age_text}. راجع التفاصيل التقنية من صفحة المزامنة."
        ),
        reason_ar=(
            f"تجاوزت التحديثات عتبة المتابعة ({OUTBOX_DELAY_MINUTES} دقيقة للتأخير أو أي حدث فاشل). "
            "لا تُعرض التفاصيل التقنية هنا حفاظًا على وضوح مركز القرار."
        ),
        expected_impact_ar="استعادة المزامنة تمنع تباين الأسعار أو التوفر بين ORDURA وتطبيقات التوصيل.",
        target_route="/catalog/sync",
        target_entity_type="BRANCH",
        target_entity_id=branch_id,
        payload_json={
            "indicator": "OUTBOX_BACKLOG",
            "failed_count": failed_count,
            "delayed_count": delayed_retrying_or_pending_count,
            "oldest_age_minutes": oldest_age_minutes,
        },
    )


def detect_acceptance_latency_spike(
    *,
    branch_id: uuid.UUID,
    recent_latencies_sec: Sequence[float],
    baseline_latencies_sec: Sequence[float],
) -> Optional[DetectedActionSignal]:
    """Operational disruption #4 (`IE-AN-002`): abnormal order acceptance/processing latency."""
    if len(recent_latencies_sec) < 3 or len(baseline_latencies_sec) < MIN_ACCEPT_LATENCY_SAMPLES:
        return None
    current_avg = statistics.fmean(recent_latencies_sec)
    check = evaluate_statistical_anomaly(
        current_value=current_avg,
        baseline_values=baseline_latencies_sec,
        metric_label_ar="متوسط زمن قبول الطلبات",
        unit_ar="ثانية",
        min_samples=MIN_ACCEPT_LATENCY_SAMPLES,
    )
    if not check.is_anomaly or check.direction != "SPIKE" or check.baseline_mean is None:
        return None
    if (current_avg - check.baseline_mean) < LATENCY_SPIKE_MIN_ABS_DELTA_SEC:
        return None
    latency_bucket = int(round(current_avg / 60.0))
    return DetectedActionSignal(
        decision_type="OPERATIONAL_DISRUPTION",
        source_type="ANOMALY_DETECTOR",
        fingerprint_key=f"disruption:latency:{branch_id}",
        evidence_hash=compute_evidence_hash("latency", branch_id, latency_bucket),
        priority_score=max(68.0, check.severity_score),
        title_ar="تباطؤ غير معتاد في زمن قبول الطلبات",
        summary_ar=(
            f"متوسط زمن قبول الطلبات الأخير {current_avg / 60.0:.1f} دقيقة "
            f"مقابل متوسط مرجعي {check.baseline_mean / 60.0:.1f} دقيقة."
        ),
        reason_ar=check.explanation_ar,
        expected_impact_ar="تسريع الاستجابة في الكاشير يقلّل احتمالية إلغاء الطلبات وتأخر التسليم للمندوب.",
        target_route="/cashier",
        target_entity_type="BRANCH",
        target_entity_id=branch_id,
        payload_json={
            "indicator": "ACCEPTANCE_LATENCY_SPIKE",
            "current_avg_sec": round(current_avg, 1),
            "baseline_mean_sec": check.baseline_mean,
            "z_score": check.z_score,
        },
    )


def detect_silent_out_of_stock_signal(
    *,
    branch_id: uuid.UUID,
    menu_item_id: uuid.UUID,
    internal_sku: str,
    item_name_ar: str,
    integration_id: uuid.UUID,
    partner_name: str,
    daypart_label_ar: str,
    is_best_seller: bool,
    is_available: bool,
    is_mapped: bool,
    partner_daypart_orders: int,
    other_partner_item_qty: int,
    observed_item_qty_on_partner: int,
    baseline_item_qty_series: Sequence[float],
) -> Optional[DetectedActionSignal]:
    """
    Silent Out-of-Stock Detector (`IE-CAT-002`).
    Strictly advisory: phrases finding as a potential visibility/availability/mapping issue
    at the partner and NEVER modifies `is_available`.
    """
    if (
        not is_best_seller
        or not is_available
        or not is_mapped
        or observed_item_qty_on_partner > 0
        or len(baseline_item_qty_series) < SILENT_OOS_MIN_BASELINE_SAMPLES
    ):
        return None
    if (
        partner_daypart_orders < SILENT_OOS_MIN_PARTNER_ACTIVE_ORDERS
        and other_partner_item_qty < SILENT_OOS_MIN_OTHER_PARTNER_QTY
    ):
        return None
    avg_qty = statistics.fmean(baseline_item_qty_series)
    if avg_qty < SILENT_OOS_MIN_BASELINE_AVG_QTY:
        return None
    ev_bucket = f"{daypart_label_ar}:{int(round(avg_qty))}:{other_partner_item_qty > 0}"
    return DetectedActionSignal(
        decision_type="SILENT_OUT_OF_STOCK",
        source_type="CATALOG_MONITOR",
        fingerprint_key=f"silent_oos:{branch_id}:{menu_item_id}:{integration_id}",
        evidence_hash=compute_evidence_hash("silent_oos", branch_id, menu_item_id, integration_id, ev_bucket),
        priority_score=min(94.0, round(74.0 + min(20.0, avg_qty * 3.0), 2)),
        title_ar=f"احتمال مشكلة ظهور/توفر/ربط للصنف «{item_name_ar}» لدى {partner_name}",
        summary_ar=(
            f"الصنف الأكثر مبيعًا «{item_name_ar}» ({internal_sku}) متاح ومربوط لكنه سجل 0 مبيعات "
            f"لدى {partner_name} خلال فترة {daypart_label_ar} "
            f"(المتوسط المرجعي {avg_qty:.1f} وحدة)."
        ),
        reason_ar=(
            "احتمال مشكلة ظهور/توفر/ربط لدى الشريك وليس تأكيد نفاد فعلي؛ "
            + (
                f"بينما باع الصنف {other_partner_item_qty} وحدة لدى شريك آخر خلال نفس النافذة. "
                if other_partner_item_qty >= SILENT_OOS_MIN_OTHER_PARTNER_QTY
                else f"رغم استمرار استقبال {partner_daypart_orders} طلبات نشطة عبر القناة. "
            )
            + "لا يُعدّل النظام توفر الصنف تلقائيًا."
        ),
        expected_impact_ar="مراجعة حالة الظهور والربط قد تمنع خسارة مبيعات صنف رئيسي لدى الشريك.",
        target_route="/catalog/mappings",
        target_entity_type="MENU_ITEM",
        target_entity_id=menu_item_id,
        integration_id=integration_id,
        payload_json={
            "indicator": "SILENT_OUT_OF_STOCK_SUSPECTED",
            "disclaimer_ar": "احتمال مشكلة ظهور/توفر/ربط لدى الشريك — ليس تأكيد نفاد فعلي.",
            "daypart_label_ar": daypart_label_ar,
            "baseline_avg_qty": round(avg_qty, 2),
            "other_partner_item_qty": other_partner_item_qty,
            "partner_daypart_orders": partner_daypart_orders,
        },
    )


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
