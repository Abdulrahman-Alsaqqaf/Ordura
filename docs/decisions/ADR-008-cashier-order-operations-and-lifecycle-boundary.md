# ADR-008: حدود عمليات الطلبات للكاشير ودورة الطلب التشغيلية للمطعم

## الحالة (Status)
**مقبول (Accepted) — مسار `S0` (فرع `feat/product-s0-s2-permissions-lifecycle`)**

## التاريخ (Date)
2026-12-26

## السياق (Context)
أرسى [`ADR-001`](./ADR-001-platform-scope-and-core-stack.md) نطاق ORDURA الأولي كمنصة تكامل بيانات وتحليلات دون تعديل حالات الطلبات بواسطة طاقم المطعم. ومع تطور المنتج لتوفير واجهة تشغيل فعلية للكاشير (`ORDURA Cashier`)، ظهرت الحاجة لتعريف مسار تشغيلي واضح ومستقل يتيح للمطعم قبول الطلبات أو رفضها وتحديث مراحل تحضيرها وتسليمها للمندوب دون كسر استقرار خط الاستيعاب الوارد (`Inbound Ingestion`) أو تعديل الأصول المجمدة (`ADR-001..006`, `Migrations 001–006`).

> **تنبيه ترقيم:** الرقم **`ADR-007`** محجوز مسبقاً في [`ORDURA_Integrated_Development_Roadmap_v1.0.md`](../planning/ORDURA_Integrated_Development_Roadmap_v1.0.md) و`Ordura-Partners/README.md` لموضوع **`Centralized Catalog, Promotions & Outbound Partner Synchronization`**. لذلك يعتمد هذا القرار الرقم التالي المتاح **`ADR-008`**.

## القرار (Decision)

### 1. الفصل المعماري بين المسارات الثلاثة (`Integration Boundaries`)
1. **`Inbound Integration` (`Partner → ORDURA`):** استقبال `Webhooks` الشركاء، التحقق من التوقيع، التخزين الخام (`raw_events`)، والمعالجة الدائمة عبر `WorkerRuntime` (`PARSE_RAW`, `APPLY_EVENT`) إلى جداول `Order Core`. يبقى معزولاً تماماً كما هو.
2. **`Order Operations` (`Restaurant / Cashier → ORDURA`):** وحدة مستقلة (`order_ops_service.py` + `api/v1/order_ops.py`) تدير الحالة التشغيلية للمطعم داخل جداول مخصصة (`order_operations_states` + `order_operation_events`) تحت `ENABLE + FORCE RLS` وعبر دور `ordura_app` فقط.
3. **`Outbound Integration` (`ORDURA → Partner`):** مسار مستقل يُبنى لاحقاً تحت `ADR-007` وعامل معزول لنشر تحديثات الكتالوج والأسعار والتوفر والعروض وأحداث المزامنة الصادرة.

### 2. دورة الطلب التشغيلية للمطعم (`Operational Lifecycle`)
تُفصل الحالة التشغيلية التجارية عن حالات مهام `Workers` و`Webhook` (`raw_events.derived_state`, `processing_jobs.state`) وعن تعداد `orders.status` الخاص بمسار `Inbound`:

- **المسار الأساسي:**
  `PENDING_RESTAURANT → ACCEPTED → PREPARING → READY_FOR_PICKUP → HANDED_TO_COURIER`
- **مسار الرفض (يشترط سبباً صريحاً غير فارغ):**
  `PENDING_RESTAURANT → REJECTED`
- **مسار الإلغاء الاستثنائي بعد القبول (يشترط سبباً صريحاً ويُسجَّل في `security_audit_logs`):**
  `ACCEPTED | PREPARING | READY_FOR_PICKUP → CANCELLED_EXCEPTION`
- **الحد التشغيلي:** تنتهي مسؤولية ORDURA التشغيلية عند **`HANDED_TO_COURIER`**. لا يُنفَّذ حالياً أي تدفق لمتابعة توصيل الطلب للعميل أو تتبع السائقين. تبقى حالة `DELIVERED` الواردة من `Inbound` حالة مرجعية فقط.

### 3. الحماية من التعارض والتكرار والتأخر
- **التحكم بالتزامن المتفائل (`Optimistic Concurrency`):** يفرض كل انتقال رقم إصدار متوقع (`expected_version`) مع قفل صف `SELECT ... FOR UPDATE`؛ أي تعارض يعيد `409 Conflict` (`VERSION_CONFLICT`).
- **عدم التكرار (`Idempotency`):** يحفظ `order_operation_events` مفتاح `idempotency_key` فريداً لكل `(tenant_id, order_id, idempotency_key)` لمنع تكرار الانتقالات عند إعادة الإرسال أو النقر المزدوج.
- **السجل الزمني غير القابل للتعديل (`Append-Only`):** يُحفظ كل انتقال في `order_operation_events` مع مشغّل قاعدة بيانات يمنع `UPDATE` و`DELETE`.
- **تنبيه التأخر في قبول الطلب (`SLA Delay Alert`):** يُحسب `accept_deadline_at` عند إدراج الطلب في طابور العمليات (`received_at + ORDER_OPS_ACCEPT_SLA_SECONDS`). عند التجاوز يُعاد `is_acceptance_overdue = true` و`overdue_seconds` **دون أي رفض تلقائي**.

### 4. الحفاظ على الثوابت القائمة
- تبقى `Custom Auth`، و`Modular Monolith`، و`PostgreSQL FORCE RLS`، وحراس `F-14`، و`T45`، و`WorkerRuntime` دون تغيير أو تعطيل.
- لا تتصل وحدة `Order Operations` بقواعد بيانات أو واجهات الشركاء مباشرةً.

## الآثار والنتائج (Consequences)
- إتاحة عمليات `Cashier` كاملة وآمنة ومختبرة بالتوازي مع خط `Inbound` القائم دون كسر أي عقد تكامل حالي (`v2.3.0`).
- جاهزية البنية لربط واجهة `S3 — Cashier UI` ولنشر أحداث الحالة لاحقاً عبر `Outbound Integration` (`ADR-007`).
- تمييز واضح بين نتائج اختبار التحمل القديم (`DELIVERED` عبر `SOURCE`) واختبارات الدورة التشغيلية الجديدة (`HANDED_TO_COURIER` عبر `STAFF`).
