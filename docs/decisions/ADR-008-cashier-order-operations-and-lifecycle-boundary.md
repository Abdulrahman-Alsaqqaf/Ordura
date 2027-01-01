# ADR-008: حدود عمليات الطلبات للكاشير ودورة الطلب التشغيلية والصلاحيات الديناميكية

## الحالة (Status)
**مقبول (Accepted) — مسار `S0 / S1 / S2` (فرع `feat/product-s0-s2-permissions-lifecycle`)**

## التاريخ (Date)
2026-12-26

## السياق (Context)
أرسى [`ADR-001`](./ADR-001-platform-scope-and-core-stack.md) نطاق ORDURA الأولي كمنصة تكامل بيانات وتحليلات دون تعديل حالات الطلبات بواسطة طاقم المطعم، واعتمدت [`Migration 006`](../../alembic/versions/2026_12_16_1930-b2c3d4e5f606_006_auth_sessions_and_refresh_rotation.py) نظام `Custom Auth` بثلاثة أدوار ثابتة (`PLATFORM_SUPER_ADMIN`, `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`). ومع تطور المنتج لتوفير واجهة تشغيل فعلية للكاشير (`ORDURA Cashier`)، ظهرت الحاجة في قرار معماري واحد إلى:

1. تعريف مسار تشغيلي واضح ومستقل يتيح للمطعم قبول الطلبات أو رفضها وتحديث مراحل تحضيرها وتسليمها للمندوب دون كسر خط الاستيعاب الوارد (`Inbound Ingestion`) أو تعديل الأصول المجمدة (`ADR-001..006`, `Migrations 001–006`).
2. إضافة صلاحيات ديناميكية مقيّدة بالمستأجر والفرع فوق `Custom Auth` الحالية دون استبدالها أو تكرار أنظمة المصادقة والتدقيق.

> **تنبيه ترقيم:** الرقم **`ADR-007`** محجوز مسبقاً في [`ORDURA_Integrated_Development_Roadmap_v1.0.md`](../planning/ORDURA_Integrated_Development_Roadmap_v1.0.md) و`Ordura-Partners/README.md` لموضوع **`Centralized Catalog, Promotions & Outbound Partner Synchronization`**. ولا يوجد أي تعارض مع الرقم **`ADR-008`** في المستودع أو `origin/main` أو الفروع البعيدة، لذا جُمعت جميع قرارات `S0/S1/S2` في هذا القرار الواحد (`ADR-008`) فقط.
> كما تبقى `Migrations 001–006` مجمدة دون تعديل، ولم تكن `Migration 007` موجودة في `origin/main` أو أي فرع بعيد؛ لذا أُضيفت الترحيلات المحلية الخطية `007` (`c3d4e5f60707`) و`008` (`d4e5f6070808`) على هذا الفرع فقط، مع التنبيه إلى ضرورة استخدام الرقم الخطي التالي (`009`) لاحقاً لمسار المزامنة الصادرة عند اعتماده.

## القرار (Decision)

### الجزء الأول: الفصل المعماري ودورة الطلب التشغيلية (`S2 — Order Operations`)

#### 1. الحدود المعمارية الثلاثة (`Integration Boundaries`)
1. **`Inbound Integration` (`Partner → ORDURA`):** استقبال `Webhooks` الشركاء، التحقق من التوقيع، التخزين الخام (`raw_events`)، والمعالجة الدائمة عبر `WorkerRuntime` (`PARSE_RAW`, `APPLY_EVENT`) إلى جداول `Order Core`. يبقى معزولاً تماماً كما هو.
2. **`Order Operations` (`Restaurant / Cashier → ORDURA`):** وحدة مستقلة (`order_ops_service.py` + `api/v1/order_ops.py`) تدير الحالة التشغيلية للمطعم داخل جداول مخصصة (`order_operations_states` + `order_operation_events`) تحت `ENABLE + FORCE RLS` وعبر دور `ordura_app` فقط (`0` صلاحيات للعمال).
3. **`Outbound Integration` (`ORDURA → Partner`):** مسار مستقل يُبنى لاحقاً تحت `ADR-007` وعامل معزول لنشر تحديثات الكتالوج والأسعار والتوفر والعروض وأحداث المزامنة الصادرة.

#### 2. دورة الطلب التشغيلية للمطعم (`Operational Lifecycle`)
تُفصل الحالة التشغيلية التجارية عن حالات مهام `Workers` و`Webhook` (`raw_events.derived_state`, `processing_jobs.state`) وعن تعداد `orders.status` الخاص بمسار `Inbound`:

- **المسار الأساسي:**
  `PENDING_RESTAURANT → ACCEPTED → PREPARING → READY_FOR_PICKUP → HANDED_TO_COURIER`
- **القبول يبدأ التجهيز مباشرة (تحديث 2026-12-30):** طلب الانتقال إلى `ACCEPTED` يسجّل `ACCEPTED` ثم `PREPARING` في المعاملة نفسها، بحدثين منفصلين في `order_operation_events` وزيادة رقم الإصدار بمقدار `2`. تكفي صلاحية `orders.accept`، ويحمل حدث القبول وحده مفتاح `idempotency_key`، وتستلم شركة التوصيل تحديثاً واحداً بالحالة `PREPARING`. يبقى الانتقال `ACCEPTED → PREPARING` مسموحاً للطلبات التي قُبلت قبل هذا التحديث.
- **مسار الرفض (يشترط سبباً صريحاً غير فارغ):**
  `PENDING_RESTAURANT → REJECTED`
- **مسار الإلغاء الاستثنائي بعد القبول (يشترط سبباً صريحاً ويُسجَّل في `security_audit_logs`):**
  `ACCEPTED | PREPARING | READY_FOR_PICKUP → CANCELLED_EXCEPTION`
- **الحد التشغيلي:** تنتهي مسؤولية ORDURA التشغيلية عند **`HANDED_TO_COURIER`**. لا يُنفَّذ حالياً أي تدفق لمتابعة توصيل الطلب للعميل أو تتبع السائقين. تبقى حالة `DELIVERED` الواردة من `Inbound` حالة مرجعية فقط.

#### 3. الحماية من التعارض والتكرار والتأخر
- **التحكم بالتزامن المتفائل (`Optimistic Concurrency`):** يفرض كل انتقال رقم إصدار متوقع (`expected_version`) مع قفل صف `SELECT ... FOR UPDATE`؛ أي تعارض يعيد `409 Conflict` (`VERSION_CONFLICT`).
- **عدم التكرار (`Idempotency`):** يحفظ `order_operation_events` مفتاح `idempotency_key` فريداً لكل `(tenant_id, order_id, idempotency_key)` لمنع تكرار الانتقالات عند إعادة الإرسال أو النقر المزدوج.
- **الذرية والسجل غير القابل للتعديل (`Atomic Append-Only`):** يُنفَّذ تحديث `order_operations_states` وإدراج `order_operation_events` ضمن معاملة قاعدة بيانات واحدة بحيث يؤدي أي فشل في إدراج الحدث إلى تراجع كامل (`ROLLBACK`). ويمنع مشغّل قاعدة البيانات `trg_ooe_append_only` أي `UPDATE` أو `DELETE` على `order_operation_events`.
- **تنبيه التأخر في قبول الطلب (`SLA Delay Alert`):** يُحسب `accept_deadline_at` عند إدراج الطلب في طابور العمليات (`received_at + ORDER_OPS_ACCEPT_SLA_SECONDS`). عند التجاوز يُعاد `is_acceptance_overdue = true` و`overdue_seconds` **دون أي رفض تلقائي**. وتعرض شاشة الكاشير تنبيهاً مع صوت للطلب المتأخر، ويعود التنبيه كل 5 دقائق حتى يُقبل الطلب أو يُرفض.

---

### الجزء الثاني: نموذج الصلاحيات الديناميكية المقيّد بالمستأجر والفرع (`S1 — Dynamic Permissions`)

#### 1. البناء فوق `Custom Auth` دون استبداله
- تبقى جلسات `auth_sessions`، وتدوير `auth_refresh_tokens` (`ordura_definer_auth`)، و`Argon2id`، و`HttpOnly Refresh Cookie`، و`Double-Submit CSRF` كما هي دون تغيير.
- تُضاف جداول الصلاحيات عبر `Migration 007` الخطية:
  - `permissions`: مرجع المنصة الثابت لمفاتيح الصلاحيات.
  - `user_permissions`: تعيينات ديناميكية مقيّدة بـ `tenant_id` (و`branch_id` اختيارياً حيث `NULL` يعني نطاق المستأجر كاملاً) مع عمود `is_granted` (`true` للمنح، `false` للمنع الصريح).

#### 2. مجموعة الصلاحيات الأولية (`11` مفتاحاً)
- `orders.read`
- `orders.accept`
- `orders.reject`
- `orders.update_status`
- `catalog.manage_prices`
- `catalog.manage_inventory`
- `catalog.manage_promotions`
- `settlements.read`
- `reports.read`
- `users.manage`
- `permissions.manage`

#### 3. قواعد التقييم والعزل ومنع القفل الذاتي
1. **`PLATFORM_SUPER_ADMIN`:** مرفوض دائماً (`403 Forbidden`) لجميع صلاحيات وتشغيل المستأجرين (حفظ عزل المنصة).
2. **`RESTAURANT_ADMIN` (مالك المطعم):** يمتلك جميع الصلاحيات الـ `11` افتراضياً على نطاق المستأجر، مع منع سحب `users.manage` أو `permissions.manage` من آخر مدير نشط (`Anti-Lockout Guard` → `409 Conflict`).
3. **`BRANCH_SUPERVISOR`:** يمتلك `orders.read` افتراضياً **على الفروع المسندة إليه فقط (`user_branch_assignments`)**. لا تُطبَّق أي صلاحية إضافية على فرع غير مسند؛ والوصول لأي فرع غير مصرح به يعيد `403 Forbidden`، كما تُصفّى قائمة `GET /api/v1/order-ops/queue` فعلياً حسب الفروع التي يملك فيها المشرف `orders.read`.
4. **أولوية التقييم:** المنح/المنع المخصّص على مستوى الفرع يتجاوز القاعدة العامة للمستأجر، والتي بدورها تتجاوز الافتراضي الخاص بالدور.
5. **العزل على مستوى المخطط:** يفرض `user_permissions` و`order_operations_states` و`order_operation_events` كلاً من `ENABLE + FORCE RLS` ومفاتيح `Composite Foreign Keys` (`tenant_id + user_id`, `tenant_id + branch_id`, `tenant_id + order_id`) لمنع أي ربط عابر للمستأجرين.
6. **التدقيق الأمني:** يُسجَّل كل منح أو منع أو إزالة صلاحية وكل رفض أو إلغاء استثنائي في جدول `security_audit_logs` القائم دون إنشاء جدول تدقيق مكرر.

---

### الحفاظ على الثوابت القائمة
- تبقى `Custom Auth`، و`Modular Monolith`، و`PostgreSQL FORCE RLS`، وحراس `F-14`، و`T45`، و`WorkerRuntime`، و`ADR-001..006`، و`Migrations 001–006` دون أي تعديل أو تعطيل.
- لا تتصل وحدة `Order Operations` بقواعد بيانات أو واجهات الشركاء مباشرةً.

## الآثار والنتائج (Consequences)
- قرار معماري واحد (`ADR-008`) يجمع حدود عمليات الكاشير والصلاحيات الديناميكية دون تضخم أرقام ADRs أو تعارض مع `ADR-007`.
- توافق خلفي كامل مع جميع مسارات الاستيعاب والمصادقة والمستخدمين الحاليين (`Inbound v2.3.0`).
- جاهزية فورية لربط واجهة `S3 — Cashier UI` ولنشر أحداث الحالة لاحقاً عبر `Outbound Integration` (`ADR-007`).
- تمييز واضح بين نتائج اختبار التحمل القديم (`DELIVERED` عبر `SOURCE`) واختبارات الدورة التشغيلية الجديدة (`HANDED_TO_COURIER` عبر `STAFF`).
