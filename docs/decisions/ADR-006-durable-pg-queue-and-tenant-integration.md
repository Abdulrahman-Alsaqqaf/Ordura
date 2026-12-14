# ADR-006: طابور المهام الدائم في PostgreSQL وكيان Integration المؤسسي (Durable PG Queue & Tenant-Scoped Integration)

## الحالة (Status)
**معتمد (Accepted)** — *(قرار معماري مكمّل ومحدّث لجزئيات محددة في [`ADR-001`](./ADR-001-platform-scope-and-core-stack.md) و[`ADR-003`](./ADR-003-partner-api-key-and-branch-mapping.md)، ومتوافق مع `ORDURA – Ingestion Pipeline v0.3.1.1` و[`Backend Architecture v0.1.2`](../architecture/ORDURA%20%E2%80%93%20Backend%20Architecture%20%26%20Project%20Structure%20v0.1.md))*

## التاريخ (Date)
2026-11-28

---

## السياق (Context)

1. **محدودية `FastAPI BackgroundTasks` في معالجة Webhooks الحرجة:**
   اعتمد [`ADR-001`](./ADR-001-platform-scope-and-core-stack.md) نمط `Modular Monolith` مع `PostgreSQL` وتأجيل الوسطاء الخارجيين (Kafka, RabbitMQ, Redis, Celery)، وكان التصور الأولي يعتمد على `FastAPI BackgroundTasks`. إلا أن تصميم مسار الاستقبال المعتمد (`ORDURA – Ingestion Pipeline v0.3.1.1`) يفرض فصل الحفظ الأولي الذري للحدث الخام (`T1 / T1r`) عن المعالجة اللاحقة (`T2`) مع ضمان:
   - عدم ضياع أي Webhook مقبول إذا تعطل أو أُعيد تشغيل خادم الـ API.
   - إعادة المحاولة المنضبطة، ومعالجة التزامن (`Concurrency`) ومنع التضارب (`Lock Contention`) عبر آليات التزامن في قاعدة البيانات.
   - دعم إعادة التشغيل (`Replay`) والاحتفاظ (`Retention`) دون خلط حالة الذاكرة المؤقتة بحالة الحفظ الدائم.
   وهو ما لا توفره `FastAPI BackgroundTasks` غير الدائمة (`In-Memory / Non-Durable`).

2. **ثغرة إثبات هوية المؤسسة (`tenant_id`) قبل تحليل الحمولة (`Pre-Auth`):**
   في [`ADR-003`](./ADR-003-partner-api-key-and-branch-mapping.md)، كان المفتاح يُربط مبدئياً بشركة التوصيل على مستوى المنصة (`partner_api_credentials`) مع استنتاج المؤسسة لاحقاً من `external_store_id` داخل جسم الطلب (`Payload`). غير أن مسار الاستقبال المعتمد يتطلب:
   - التحقق الأمني المسبق (`Pre-Auth`) قبل تحليل JSON.
   - تسجيل الأحداث ذات الحمولة المعطوبة (`T1r / MALFORMED_JSON`) وإرفاق `tenant_id` موثوق بها وبمهمة المعالجة (`Processing Job`) منذ لحظة `T1 / T1r`.
   - منع أي مصدر أو مفتاح من التسلل أو الإسقاط غير المقصود على مؤسسة أخرى، وضبط عزل PostgreSQL `RLS` بشكل حتمي (`Fail-Closed`) قبل المعالجة.

3. **تحديد حدود الملكية وعزل دور العامل (`Worker`) وحماية البيانات التجارية (`T45`):**
   أظهر التدقيق المعماري لـ [`ORDURA – Backend Architecture & Project Structure v0.1.md`](../architecture/ORDURA%20%E2%80%93%20Backend%20Architecture%20%26%20Project%20Structure%20v0.1.md) الحاجة إلى توثيق الفصل بين هوية التكامل وبيانات الاعتماد من جهة وإعدادات ربط حالات المصدر من جهة أخرى، مع تثبيت نموذج عزل صلاحيات العامل وحجب الأعمدة التجارية في `Order Core`.

---

## القرار (Decision)

### 1. اعتماد طابور المهام الدائم في PostgreSQL وعملية العامل المستقلة (`Standalone Worker`)
*(تحديث تشغيلي على [`ADR-001`](./ADR-001-platform-scope-and-core-stack.md))*

- يُستبدل `FastAPI BackgroundTasks` في مسار استقبال ومعالجة الـ Webhooks بنظام طابور مهام دائم (`Processing Jobs`) داخل PostgreSQL يعتمد على نمط السحب الآمن (`FOR UPDATE SKIP LOCKED`) وتنفيذه عبر عملية عامل مستقلة (`Standalone Worker Process`) ضمن نفس المستودع البرمجي (`Modular Monolith`).
- تُنفّذ المعالجة وفق بروتوكول المعاملات الذري:
  - **`T1 / T1r` (داخل الـ API):** حفظ الحدث الخام + إنشاء `Processing Job` في معاملة ذرية واحدة قبل إرجاع رد HTTP.
  - **`T2` (داخل الـ Worker):** سحب المهمة (`Claim`)، وضبط سياق المستأجر، والتحقق من مطابقة `Integration`، وتطبيق تغييرات الطلب أو تسجيل الشذوذ، وتحديث حالة المهمة.
- **الإبقاء على التأجيلات المعمارية في `ADR-001`:** يستمر تأجيل Kafka وRabbitMQ وCelery وRedis وKubernetes؛ فالمشكلة تُحل بالكامل بقدرات PostgreSQL 18.4 المعاملاتية دون إدخال وسطاء رسائل خارجيين.

### 2. تحديث نموذج مفاتيح الشركاء إلى كيان `Integration` المرتبط بالمؤسسة والمصدر (`tenant_id + source_id`)
*(تحديث على [`ADR-003`](./ADR-003-partner-api-key-and-branch-mapping.md))*

- يتحول كيان اعتماد التكامل إلى **`Integration`** يربط صراحةً بين **`(tenant_id, source_id)`** بحيث يثبت التحقق الأمني المسبق (`Pre-Auth`) هوية المؤسسة (`tenant_id`) وهوية التكامل (`integration_id`) **قبل** محاولة تحليل JSON، بما يشمل حالات الحمولة التالفة (`T1r / MALFORMED_JSON`).
- **الحفاظ الكامل على قيود `ADR-003` الحاكمة:**
  - عدم تخزين الأسرار بنص صريح، واستخدام `HMAC-SHA256` مع `Pepper` خارجي وحقل `pepper_version` للتدوير.
  - فرض أقل الصلاحيات (`Least Privilege` — كتابة للاستقبال فقط).
  - الإبقاء على قاعدة فرع واحد نشط لكل مطعم لكل شركة توصيل في MVP، وحظر إعادة استخدام `external_store_id` لنفس المصدر نهائياً حتى بعد التعطيل.
- تُترك التفاصيل الفيزيائية للجداول والأعمدة والترحيل المنظم من نموذج المرحلة الأولى إلى مرحلة **ERD** التالية والمحكومة بمراجعات `Alembic` المعتمدة.

### 3. فصل الملكية المنطقية (`Single Write Owner`) وحدود الأمان `AU-5` و`T45`
- **حدود الملكية (`Logical Ownership`):**
  - وحدة **IAM** هي المالك الوحيد للكتابة (`Single Write Owner`) على كيان `Integration` (ربط `tenant_id + source_id`، بيانات الاعتماد، التدوير، والإبطال `is_active`).
  - وحدة **Ingestion** هي المالك الوحيد للكتابة على `SourceStatusMapping` / `SourceConfig` وإصداراتها ومؤشر الإصدار النشط؛ وتقرأ من `Integration` قراءة فقط عبر واجهة عقدية محكومة دون تجاوز حدود الكتابة.
- **ترتيب `SET LOCAL` والتحقق `AU-5`:**
  - يضبط العامل سياق المستأجر أولاً عبر `SET LOCAL ordura.current_tenant_id` استناداً إلى `job.tenant_id` الموثوق، ثم يقرأ سجل `Integration` ضمن نطاق `RLS` للتحقق من `integration.tenant_id == job.tenant_id`؛ وعند عدم التطابق تُرفض المهمة (`REJECTED`) دون أي كتابة في `Order Core`.
- **ضمان `T45` وفصل أدوار العامل (`Worker Role Separation`):**
  - يُفصل وصول العامل إلى قاعدة البيانات عبر أدوار وجلسات مخصصة (`ordura_worker_claim`, `ordura_worker_apply`, `ordura_worker_release`) بدون وراثة صلاحيات وبدون `BYPASSRLS`.
  - لا يمتلك دور `ordura_worker_apply` صلاحية `SELECT` مباشرة وعامة على الأعمدة التجارية في `Order Core`؛ ويتم الوصول إلى عمليات `Order Core` عبر واجهة تنفيذ ضيقة ومضبوطة تحفظ ذرية `T2` وتمنع تسرب الأعمدة التجارية، بينما يقتصر دور `Releaser` على أعمدة المفتاح الأربعة فقط.

---

## البدائل التي تمت دراستها (Alternatives Considered)

1. **الاستمرار في استخدام `FastAPI BackgroundTasks`:**
   - **سبب الرفض:** غير دائم (`In-Memory`)، ويفقد المهام عند توقف الخادم أو إعادة تشغيله، ولا يدعم آليات الاستعادة والتزامن المطلوبة في `ORDURA – Ingestion Pipeline v0.3.1.1`.
2. **إدخال `Redis + Celery` أو `RabbitMQ / Kafka`:**
   - **سبب الرفض:** يخرق فلسفة `Mini Enterprise / Modular Monolith` في `ADR-001` ويضيف عبئاً تشغيلياً مبكراً على بيئة `Windows 11 Bare-Metal` بدون حاجة فعلية في MVP.
3. **الاعتماد على دور واحد أو `FORCE RLS` فقط لحجب الأعمدة التجارية (`T45`):**
   - **سبب الرفض:** `RLS` يعزل الصفوف على مستوى `tenant_id` ولا يحجب الأعمدة التجارية بحد ذاته داخل نفس المؤسسة؛ لذا تقرر تثبيت فصل الصلاحيات وغياب `SELECT` المباشر على الأعمدة التجارية مع واجهة تنفيذ ضيقة.

---

## الآثار والنتائج (Consequences)

- **الآثار الإيجابية:**
  - ضمان عدم فقدان أي حدث `Webhook` مقبول وتحقيق الفصل الكامل بين سرعة الاستجابة (`T1/T1r`) وأمان المعالجة (`T2`).
  - إثبات `tenant_id` حتمياً في مرحلة `Pre-Auth` حتى عند تعطل JSON (`T1r`)، وتطبيق `Fail-Closed RLS` بدون ثغرات سياق.
  - منع التداخل في الكتابة بين `IAM` و`Ingestion`، وتقليص سطح التعرض للبيانات التجارية الحساسة في العامل (`T45`).
- **الالتزامات المترتبة (Follow-ups):**
  - يجب أن يعكس تصميم **ERD** القادم نموذج `Integration` المؤسسي، وجدول المهام الدائم، وأدوار العامل الثلاثة، وواجهة `Order Core` الضيقة.
  - يُنصح بإعداد خطة ترحيل متدرجة عند الانتقال من نموذج `partner_api_credentials` الحالي في المرحلة 1 إلى نموذج `Integration` في المرحلة 2.
