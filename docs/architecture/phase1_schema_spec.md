# مواصفات التصميم الفيزيائي لقاعدة بيانات المرحلة الأولى (Phase 1 Physical Schema Specification)
> **المرجع الهندسي المعتمد لجداول ونماذج المرحلة 1 في ORDURA**  
> **الإصدار:** 1.0.0 | **تاريخ الاعتماد:** 2026-11-12 | **المحرك المستهدف:** PostgreSQL 18.4 (Local Bare-Metal)  
> **حالة الوثيقة:** معتمدة للمراجعة الفنية قبل كتابة نماذج SQLAlchemy 2.0 وتوليد أول ترحيل Alembic.

---

## 1. الفلسفة العامة والمبادئ المعمارية الحاكمة

تلتزم جداول المرحلة الأولى بصرامة بالقرارات المعمارية المعتمدة (`ADR-001` إلى `ADR-005`) والقرارات التكميلية المحسومة:
1. **النمط العلائقي الصارم (Strict Relational Integrity):** استخدام المفاتيح الأساسية من نوع `UUID` المولدة تلقائياً عبر `gen_random_uuid()`، واستخدام التوقيت العالمي مع المنطقة الزمنية `TIMESTAMPTZ` عبر `clock_timestamp()` لكافة الحقول الزمنية.
2. **عزل المستأجرين الحتمي (PostgreSQL Row-Level Security - Fail Closed):** تطبيق سياسات RLS على كافة الجداول متعددة المستأجرين مع اشتراط الرفض التلقائي (Deny All / 0 rows) عند غياب سياق المستأجر.
3. **الحماية الهيكلية بالمفاتيح المركبة (Composite Foreign Keys):** إلزامية ارتباط المستخدمين بالفروع عبر `(tenant_id, user_id)` و `(tenant_id, branch_id)` لمنع ربط مستخدم بفرع يتبع مطعماً آخر على مستوى قيود محرك قاعدة البيانات.
4. **قواعد تكامل الشركاء في النسخة الأولى (ADR-003):**
   - فرع نشط واحد فقط لكل مطعم ولكل شركة توصيل (`Partial Unique Index`).
   - حظر إعادة استخدام أو إعادة تعيين معرّف المتجر الخارجي (`external_store_id`) لنفس شركة التوصيل نهائياً حتى بعد إلغاء التفعيل (`UNIQUE(delivery_partner_id, external_store_id)`).
   - تجزئة مفاتيح الاعتماد بـ `HMAC-SHA256` مع Pepper خارجي وحقل `pepper_version`، وحظر تخزين المفاتيح كنص صريح.
5. **فرادة البريد الإلكتروني عالمياً:** فرض الفرادة عبر `UNIQUE(LOWER(email))` لمنع تضارب الحسابات في توثيق JWT.
6. **سجل التدقيق الأمني التراكمي:** جدول `security_audit_logs` غير قابل للتعديل أو الحذف (`Append-Only`) لرصد الأحداث الأمنية والإدارية الحساسة.

---

## 2. المخطط الهيكلي للعلاقات في المرحلة الأولى (Phase 1 ERD)

```
┌────────────────────────────────────────────────────────┐
│                        tenants                         │
│ ────────────────────────────────────────────────────── │
│ PK id (UUID)                                           │
│    name (VARCHAR), slug (VARCHAR UNIQUE)               │
│    commercial_registration (VARCHAR), is_active (BOOL) │
│    created_at (TIMESTAMPTZ), updated_at (TIMESTAMPTZ)  │
└────────────────────────────────────────────────────────┘
         │ 1                                   │ 1
         │                                     │
         ▼ N                                   ▼ N
┌─────────────────────────────────┐   ┌─────────────────────────────────┐
│            branches             │   │              users              │
│ ─────────────────────────────── │   │ ─────────────────────────────── │
│ PK id (UUID)                    │   │ PK id (UUID)                    │
│ FK tenant_id (UUID)             │   │ FK tenant_id (UUID, Nullable)   │
│    name (VARCHAR), code (VAR)   │   │    email (VARCHAR UNIQUE LOWER) │
│    city, district, is_active    │   │    hashed_password, role        │
│ UQ (tenant_id, code)            │   │    full_name, phone, is_active  │
│ UQ (tenant_id, id)  ◄──┐        │   │ UQ (tenant_id, id)  ◄──┐        │
└────────────────────────│────────┘   └────────────────────────│────────┘
                         │ 1                                   │ 1
                         │                                     │
                         │ N                                   │ N
                         │    ┌───────────────────────────┐    │
                         └───<│  user_branch_assignments  │>───┘
                              │ ───────────────────────── │
                              │ PK id (UUID)              │
                              │ FK (tenant_id, user_id)   │
                              │ FK (tenant_id, branch_id) │
                              │ UQ (user_id, branch_id)   │
                              └───────────────────────────┘
                                           ▲
                                           │
┌──────────────────────────┐               │ 1 (from branches)
│     delivery_partners    │               │
│ ──────────────────────── │               │
│ PK id (UUID)             │               │
│    name (VARCHAR)        │               │
│    code (VARCHAR UNIQUE) │               │ N
│    adapter_name (VARCHAR)│      ┌───────────────────────────────────┐
│    is_active (BOOLEAN)   │      │      branch_partner_mappings      │
└──────────────────────────┘      │ ───────────────────────────────── │
         │ 1                      │ PK id (UUID)                      │
         │                        │ FK tenant_id (UUID)               │
         │                        │ FK (tenant_id, branch_id)         │
         │                        │ FK delivery_partner_id (UUID)     │
         │ N                      │    external_store_id (VARCHAR)    │
         ▼                        │    is_active (BOOLEAN)            │
┌────────────────────────────────┐│ UQ (partner_id, ext_store_id)     │
│    partner_api_credentials     ││ UQ (branch_id, partner_id)        │
│ ────────────────────────────── ││ UQ (tenant_id, partner_id)        │
│ PK id (UUID)                   ││    WHERE is_active = true         │
│ FK delivery_partner_id (UUID)  │└───────────────────────────────────┘
│    key_prefix (VARCHAR UNIQUE) │
│    hashed_secret (VARCHAR)     │┌───────────────────────────────────┐
│    pepper_version (INTEGER)    ││        security_audit_logs        │
│    is_active, is_revoked       ││ ───────────────────────────────── │
│    revoked_at, expires_at      ││ PK id (UUID)                      │
│    created_at, rotated_at      ││ FK tenant_id (UUID, Nullable)     │
└────────────────────────────────┘│    actor_type, actor_id, action   │
                                  │    resource_type, resource_id     │
                                  │    ip_address, status, details    │
                                  │    created_at (TIMESTAMPTZ)       │
                                  │    (Append-Only: No UPDATE/DELETE)│
                                  └───────────────────────────────────┘
```

---

## 3. تفاصيل الجداول والأعمدة والأنواع (Table Specifications)

---

### جدول 1: المطاعم والمنظمات (`tenants`)
* **الغرض:** الكيان الأساسي الممثل للمطعم (المستأجر)، والذي تنبثق منه كافة الفروع والصلاحيات والبيانات.
* **النطاق:** Platform-scoped (يديره Platform Super Admin، ويطلع عليه مسؤول المطعم عبر RLS).

| اسم العمود | نوع البيانات (PostgreSQL 18) | القيود والقيم الافتراضية | الوصف |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | المعرف الفريد للمستأجر |
| `name` | `VARCHAR(150)` | `NOT NULL` | الاسم التجاري للمطعم |
| `slug` | `VARCHAR(100)` | `NOT NULL UNIQUE` | المعرف النصي اللطيف (URL-safe) |
| `commercial_registration` | `VARCHAR(50)` | `NULL` | رقم السجل التجاري |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT true` | حالة تفعيل حساب المطعم بالمنصة |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت إنشاء السجل بدقة UTC |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت آخر تعديل للسجل |

---

### جدول 2: الفروع الجغرافية للمطاعم (`branches`)
* **الغرض:** الفروع والمطابخ التشغيلية التابعة لكل مطعم.
* **النطاق:** Tenant-scoped (خاضع لسياسات RLS الصارمة).

| اسم العمود | نوع البيانات (PostgreSQL 18) | القيود والقيم الافتراضية | الوصف |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | المعرف الفريد للفرع |
| `tenant_id` | `UUID` | `NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT` | معرف المطعم المالك للفرع |
| `name` | `VARCHAR(150)` | `NOT NULL` | اسم الفرع (مثال: فرع العليا) |
| `code` | `VARCHAR(50)` | `NOT NULL` | الكود التعريفي للفرع لدى المطعم (مثال: `RYD-01`) |
| `city` | `VARCHAR(100)` | `NOT NULL` | المدينة |
| `district` | `VARCHAR(100)` | `NULL` | الحي الجغرافي |
| `latitude` | `NUMERIC(9, 6)` | `NULL` | خط العرض الجغرافي |
| `longitude` | `NUMERIC(9, 6)` | `NULL` | خط الطول الجغرافي |
| `phone` | `VARCHAR(30)` | `NULL` | هاتف الاتصال بالفرع |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT true` | حالة تشغيل الفرع |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت الإنشاء |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت آخر تعديل |

* **القيود والفهارس الإلزامية في `branches`:**
  - `CONSTRAINT uq_branches_tenant_code UNIQUE (tenant_id, code)`: فرادة كود الفرع داخل نفس المطعم.
  - `CONSTRAINT uq_branches_tenant_id UNIQUE (tenant_id, id)`: **قيد مركب فريد إلزامي** لتمكين الجداول الأخرى من الإشارة إليه بالمفتاح المركب `(tenant_id, branch_id)`.

---

### جدول 3: المستخدمين والحسابات (`users`)
* **الغرض:** إدارة هويات المستخدمين وصلاحيات الدخول (Platform Super Admin، Restaurant Admin، Branch Supervisor).
* **النطاق:** Multi-tenant مع دعم المستخدمين المركزيين.

| اسم العمود | نوع البيانات (PostgreSQL 18) | القيود والقيم الافتراضية | الوصف |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | المعرف الفريد للمستخدم |
| `tenant_id` | `UUID` | `NULL REFERENCES tenants(id) ON DELETE RESTRICT` | معرف المطعم (فارغ `NULL` حصراً للمدير العام للمنصة) |
| `email` | `VARCHAR(255)` | `NOT NULL` | البريد الإلكتروني للمستخدم |
| `hashed_password` | `VARCHAR(255)` | `NOT NULL` | كلمة المرور المشفرة (Argon2id) |
| `full_name` | `VARCHAR(150)` | `NOT NULL` | الاسم الكامل للمستخدم |
| `phone` | `VARCHAR(30)` | `NULL` | رقم الجوال |
| `role` | `VARCHAR(50)` | `NOT NULL` | الدور التشغيلي للمستخدم |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT true` | حالة تفعيل حساب المستخدم |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت الإنشاء |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت آخر تعديل |

* **القيود المعتمدة في `users`:**
  - `CREATE UNIQUE INDEX uq_users_lower_email ON users (LOWER(email))`: **فرادة البريد الإلكتروني عالمياً** عبر فهرس غير حساس للأحرف (`Approved Decision`).
  - `CONSTRAINT ck_users_role CHECK (role IN ('PLATFORM_SUPER_ADMIN', 'RESTAURANT_ADMIN', 'BRANCH_SUPERVISOR'))`.
  - `CONSTRAINT ck_users_tenant_role CHECK ((role = 'PLATFORM_SUPER_ADMIN' AND tenant_id IS NULL) OR (role != 'PLATFORM_SUPER_ADMIN' AND tenant_id IS NOT NULL))`: ضمان عدم ربط Super Admin بمستأجر محدد، وإلزام ربط الأدوار الأخرى بمستأجر.
  - `CONSTRAINT uq_users_tenant_id UNIQUE (tenant_id, id)`: **قيد مركب فريد إلزامي** لدعم المفاتيح الأجنبية المركبة في جدول إسناد الفروع.

---

### جدول 4: إسناد الفروع للمشرفين (`user_branch_assignments`)
* **الغرض:** الربط الصريح بين مشرف الفرع (`BRANCH_SUPERVISOR`) والفروع المحددة المسموح له بإدارتها داخل نفس المطعم.
* **النطاق:** Tenant-scoped (خاضع لسياسات RLS الصارمة).

| اسم العمود | نوع البيانات (PostgreSQL 18) | القيود والقيم الافتراضية | الوصف |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | المعرف الفريد للربط |
| `tenant_id` | `UUID` | `NOT NULL` | معرف المستأجر (مشترك ومقيد مركباً) |
| `user_id` | `UUID` | `NOT NULL` | معرف المستخدم المسند |
| `branch_id` | `UUID` | `NOT NULL` | معرف الفرع المسند |
| `assigned_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت الإسناد |

* **المفاتيح الأجنبية المركبة الإلزامية (Composite Foreign Keys):**
  - `CONSTRAINT fk_user_branch_user FOREIGN KEY (tenant_id, user_id) REFERENCES users(tenant_id, id) ON DELETE CASCADE`: يمنع إسناد مستخدم إلا إذا كان ينتمي حصرياً لنفس المستأجر `tenant_id`.
  - `CONSTRAINT fk_user_branch_branch FOREIGN KEY (tenant_id, branch_id) REFERENCES branches(tenant_id, id) ON DELETE CASCADE`: يمنع إسناد فرع إلا إذا كان يتبع حصرياً لنفس المستأجر `tenant_id`.
  - `CONSTRAINT uq_user_branch_assignment UNIQUE (user_id, branch_id)`: منع التكرار لنفس المستخدم والفرع.

---

### جدول 5: شركات ومنصات التوصيل (`delivery_partners`)
* **الغرض:** دليل المنصات وشركات التوصيل المدعومة مركزياً (Partner A, Partner B, Partner C).
* **النطاق:** Platform-level (يديره Platform Super Admin، متاح للقراءة لمسؤولي المطاعم).

| اسم العمود | نوع البيانات (PostgreSQL 18) | القيود والقيم الافتراضية | الوصف |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | المعرف الفريد للشركة |
| `name` | `VARCHAR(100)` | `NOT NULL` | الاسم الرسمي لمنصة التوصيل |
| `code` | `VARCHAR(50)` | `NOT NULL UNIQUE` | الرمز البرمجي للشركة (مثال: `partner_a`) |
| `adapter_name` | `VARCHAR(50)` | `NOT NULL` | اسم فئة المحول المعتمدة في كود بايثون |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT true` | حالة تفعيل المنصة بالكامل |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت الإنشاء |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت التعديل |

---

### جدول 6: بيانات اعتماد وتوثيق الشركاء (`partner_api_credentials`)
* **الغرض:** تخزين بيانات اعتماد واجهات التكامل (M2M Webhooks) لشركات التوصيل للتحقق من هوية الشريك وتطبيق امتيازات الحد الأدنى.
* **النطاق:** Platform Security Scoped (محمي ومشفر بـ Pepper خارجي، يديره Platform Super Admin فقط).

| اسم العمود | نوع البيانات (PostgreSQL 18) | القيود والقيم الافتراضية | الوصف |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | المعرف الفريد لبيانات الاعتماد |
| `delivery_partner_id` | `UUID` | `NOT NULL REFERENCES delivery_partners(id) ON DELETE CASCADE` | معرف شركة التوصيل |
| `key_prefix` | `VARCHAR(16)` | `NOT NULL UNIQUE` | بادئة المفتاح العامة للتعرف السريع في B-tree |
| `hashed_secret` | `VARCHAR(128)` | `NOT NULL` | بصمة المفتاح المشفرة بـ HMAC-SHA256 مع الـ Pepper |
| `pepper_version` | `INTEGER` | `NOT NULL DEFAULT 1` | إصدار قيمة الـ Pepper لتسهيل التدوير بدون توقف |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT true` | حالة سريان المفتاح |
| `is_revoked` | `BOOLEAN` | `NOT NULL DEFAULT false` | هل تم إبطال المفتاح يدوياً |
| `revoked_at` | `TIMESTAMPTZ` | `NULL` | توقيت الإبطال |
| `expires_at` | `TIMESTAMPTZ` | `NULL` | توقيت انتهاء الصلاحية |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت الإصدار |
| `rotated_at` | `TIMESTAMPTZ` | `NULL` | توقيت التدوير |

* **القيود:**
  - `CONSTRAINT ck_partner_credentials_revocation CHECK (is_revoked = false OR revoked_at IS NOT NULL)`.
  - **يُحظر منعاً باتاً تخزين الـ Secret كنص صريح (Plain Text)**.

---

### جدول 7: ربط الفروع بمتاجر الشركاء (`branch_partner_mappings`)
* **الغرض:** مطابقة الفرع الداخلي للمطعم مع معرف المتجر الخارجي لدى كل شركة توصيل (`external_store_id`).
* **النطاق:** Tenant-scoped للإدارة، ويُستعلم عنه في بوابة الاستيعاب لتحديد الوجهة.

| اسم العمود | نوع البيانات (PostgreSQL 18) | القيود والقيم الافتراضية | الوصف |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | المعرف الفريد لسجل الربط |
| `tenant_id` | `UUID` | `NOT NULL` | معرف المستأجر |
| `branch_id` | `UUID` | `NOT NULL` | معرف الفرع الداخلي |
| `delivery_partner_id` | `UUID` | `NOT NULL REFERENCES delivery_partners(id) ON DELETE RESTRICT` | معرف شركة التوصيل |
| `external_store_id` | `VARCHAR(150)` | `NOT NULL` | معرّف المتجر لدى شركة التوصيل |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT true` | حالة نشاط الربط واستقبال الطلبات |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت إنشاء الربط |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت آخر تعديل |

* **المفتاح الأجنبي المركب والقيود المعمارية الإلزامية (`ADR-003`):**
  - `CONSTRAINT fk_branch_partner_branch FOREIGN KEY (tenant_id, branch_id) REFERENCES branches(tenant_id, id) ON DELETE RESTRICT`: تأكيد تطابق المستأجر والفرع هيكلياً.
  - `CONSTRAINT uq_branch_partner_external_store UNIQUE (delivery_partner_id, external_store_id)`: **حظر إعادة استخدام معرف المتجر الخارجي نهائياً** لنفس شركة التوصيل حتى بعد تعطيل الربط القديم (`is_active = false`).
  - `CONSTRAINT uq_branch_partner_branch_partner UNIQUE (branch_id, delivery_partner_id)`: منع ربط نفس الفرع بنفس شركة التوصيل أكثر من مرة.
  - `CREATE UNIQUE INDEX uq_branch_partner_active_tenant ON branch_partner_mappings (tenant_id, delivery_partner_id) WHERE is_active = true`: **قاعدة الفرع النشط الواحد في MVP** (لا يُسمح بأكثر من فرع نشط واحد لنفس المطعم ونفس شركة التوصيل في نفس الوقت).

---

### جدول 8: سجل التدقيق الأمني التراكمي (`security_audit_logs`)
* **الغرض:** سجل تدقيق أمني غير قابل للتعديل أو الحذف (`Append-Only`) يرصد العمليات الحساسة (إنشاء/تدوير مفاتيح الشركاء، تعديل الصلاحيات، محاولات الدخول الفاشلة، أو محاولات خرق RLS).
* **النطاق:** Audit Store (محمي بصلاحيات الكتابة والإضافة فقط).

| اسم العمود | نوع البيانات (PostgreSQL 18) | القيود والقيم الافتراضية | الوصف |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `PRIMARY KEY DEFAULT gen_random_uuid()` | المعرف الفريد لسجل التدقيق |
| `tenant_id` | `UUID` | `NULL REFERENCES tenants(id) ON DELETE RESTRICT` | معرف المستأجر المتأثر (فارغ للأحداث العامة) |
| `actor_type` | `VARCHAR(50)` | `NOT NULL` | نوع المنفذ (`USER`, `PARTNER_API`, `SYSTEM`) |
| `actor_id` | `VARCHAR(100)` | `NOT NULL` | معرف المستخدم أو بادئة مفتاح الشريك |
| `ip_address` | `INET` | `NULL` | عنوان الـ IP لمصدر الطلب |
| `user_agent` | `VARCHAR(255)` | `NULL` | بصمة المتصفح أو عميل الـ HTTP |
| `action` | `VARCHAR(100)` | `NOT NULL` | اسم الإجراء الأمني المنفذ |
| `resource_type` | `VARCHAR(100)` | `NOT NULL` | نوع الكيان المستهدف |
| `resource_id` | `VARCHAR(100)` | `NULL` | معرف الكيان المستهدف |
| `status` | `VARCHAR(20)` | `NOT NULL` | نتيجة العملية (`SUCCESS`, `FAILURE`, `WARNING`) |
| `details` | `JSONB` | `NOT NULL DEFAULT '{}'::jsonb` | تفاصيل إضافية عن الحمولة والتغييرات |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT clock_timestamp()` | توقيت وقوع الحدث بدقة UTC |

* **قاعدة منع التعديل والحذف (Append-Only Enforcement):**
  تطبيق دالة ومحفز (Trigger) في PostgreSQL يرفض أي محاولة لـ `UPDATE` أو `DELETE` على هذا الجدول:
  ```sql
  CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
  RETURNS TRIGGER AS $$
  BEGIN
    RAISE EXCEPTION 'Security audit log entries are immutable and cannot be updated or deleted.';
  END;
  $$ LANGUAGE plpgsql;

  CREATE TRIGGER trg_security_audit_logs_immutable
  BEFORE UPDATE OR DELETE ON security_audit_logs
  FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();
  ```

---

## 4. تصميم سياسات الأمان على مستوى الصفوف (PostgreSQL RLS Design)

### أ. تصنيف الجداول من حيث الخضوع لـ RLS:
1. **الجداول المعزولة بسياسات RLS الإلزامية (Tenant-Scoped & Protected Tables):**
   - `tenants` (خاضع لـ RLS: مستخدم المطعم يرى فقط سجل مطعمه، والمدير العام يرى الكل).
   - `branches` (خاضع لـ RLS الصارم).
   - `users` (خاضع لـ RLS مع استثناء المصادقة الآمنة عبر `ordura.auth_email`).
   - `user_branch_assignments` (خاضع لـ RLS الصارم).
   - `branch_partner_mappings` (خاضع لـ RLS المزدوج: مستخدم المطعم لشؤون مطعمه، أو شريك التوصيل الموثق عبر `ordura.current_partner_id` لاستعلام متاجره فقط).
   - `security_audit_logs` (خاضع لـ RLS: كل مستأجر يرى سجلاته الخاصة، والمدير العام يرى سجلات المنصة).
2. **الجداول العامة أو المركزية للمنصة (Platform Catalog & Ingestion Credentials):**
   - `delivery_partners` (متاح للقراءة العامة لكافة المستأجرين، وتعديله مقتصر على مدير المنصة).
   - `partner_api_credentials` (مقتصر أمنياً على مدير المنصة وبوابة استيعاب البيانات للتحقق من المفتاح).

---

### ب. حل معضلة تسجيل الدخول (The Auth Login Deadlock Solution على `users`):
* **طبيعة المشكلة:** عند إرسال البريد وكلمة المرور إلى `/api/v1/auth/login`، لا تعرف المنصة بعد معرف المستأجر `tenant_id` ولا دور المستخدم؛ فإذا كان الاستعلام مقيداً بـ `ordura.current_tenant_id`، سيعيد الاستعلام صفر صفوف ولن ينجح أي تسجيل دخول.
* **الحل المعتمد (Transaction-Scoped Auth Email Parameter):**
  داخل المعاملة القصيرة المخصصة لتسجيل الدخول حصراً، يقوم موجه المصادقة بحقن البريد المستهدف في متغير جلسة مؤقت:
  ```sql
  SET LOCAL ordura.auth_email = 'user@example.com';
  ```
  وتتضمن سياسة RLS على جدول `users` شرطاً دقيقاً يسمح بقراءة الصف المطابق تماماً لهذا البريد دون غيره:
  ```sql
  CREATE POLICY users_tenant_isolation_policy ON users
  FOR ALL
  TO ordura_app
  USING (
    -- 1. مدير المنصة العام يرى الجميع
    (current_setting('ordura.is_platform_admin', true) = 'true')
    OR
    -- 2. مستخدم مسجل الدخول يرى مستخدمي مطعمه فقط
    (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
    OR
    -- 3. استعلام تسجيل الدخول: يسمح فقط بالصف المطابق للبريد المدخل داخل معاملة تسجيل الدخول
    (
      NULLIF(current_setting('ordura.auth_email', true), '') IS NOT NULL
      AND
      LOWER(email) = LOWER(current_setting('ordura.auth_email', true))
    )
  )
  WITH CHECK (
    -- يمنع إنشاء أو تعديل المستخدمين عبر auth_email؛ التعديل يتطلب سياق مستأجر أو مدير عام حصراً
    (current_setting('ordura.is_platform_admin', true) = 'true')
    OR
    (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
  );
  ```
  *(بديل مكافئ مدعوم: دالة PostgreSQL مخزنة بصلاحية `SECURITY DEFINER` باسم `fn_auth_find_user_by_email(email)` تعيد صف المستخدم المطابق للبريد فقط).*

---

### ج. حل معضلة مطابقة المتاجر في الـ Webhooks (على `branch_partner_mappings`):
* **طبيعة المشكلة:** عندما ترسل شركة التوصيل Webhook يحتوي على `external_store_id` ومفتاح الشريك، فإنها لا تعرف `tenant_id` الخاص بـ ORDURA؛ بل إن بوابة الاستيعاب تحتاج لقراءة جدول `branch_partner_mappings` لاكتشاف `tenant_id` و `branch_id`. فإذا كانت سياسة RLS تشترط `ordura.current_tenant_id` مسبقاً، فستفشل المطابقة فوراً.
* **الحل المعتمد (Partner-Scoped Ingestion Query):**
  بعد التحقق من صحة مفتاح الشريك في بوابة الـ Webhook ومعرفة `delivery_partner_id`، تقوم البوابة بحقن معرف الشريك في الجلسة:
  ```sql
  SET LOCAL ordura.current_partner_id = '<delivery_partner_uuid>';
  ```
  وتُضبط سياسة RLS لجدول `branch_partner_mappings` كالتالي:
  ```sql
  CREATE POLICY bpm_tenant_isolation_policy ON branch_partner_mappings
  FOR ALL
  TO ordura_app
  USING (
    -- 1. مدير المنصة العام
    (current_setting('ordura.is_platform_admin', true) = 'true')
    OR
    -- 2. مستخدم المطعم (قراءة وإدارة روابط مطعمه)
    (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
    OR
    -- 3. شريك التوصيل الموثق: يسمح بقراءة روابط متاجره التابعة له فقط في بوابة الاستيعاب (Least Privilege)
    (
      delivery_partner_id = NULLIF(current_setting('ordura.current_partner_id', true), '')::uuid
    )
  )
  WITH CHECK (
    (current_setting('ordura.is_platform_admin', true) = 'true')
    OR
    (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
  );
  ```
  *الأثر الأمني:* يطبق مبدأ امتيازات الحد الأدنى (Least Privilege)؛ فالشريك (Partner A) لا يستطيع بأي حال قراءة روابط الشريك (Partner B)، وبمجرد مطابقة الفرع والتحقق من نشاطه (`is_active = true`)، تستخرج البوابة `tenant_id` وتحقنه فوراً في `ordura.current_tenant_id` لإكمال إدخال الطلب والأحداث لبقية المعاملة.

---

### د. حماية جدول المطاعم (`tenants`) بسياسة RLS:
يتم تفعيل وفرض سياسة RLS على جدول `tenants` لمنع مسؤولي المطاعم من الاطلاع على سجلات المطاعم الأخرى:
```sql
ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;

CREATE POLICY tenants_tenant_isolation_policy ON tenants
FOR ALL
TO ordura_app
USING (
  -- 1. مدير المنصة العام يرى كافة المطاعم
  (current_setting('ordura.is_platform_admin', true) = 'true')
  OR
  -- 2. مستخدم المطعم يرى فقط صف المطعم الخاص به
  (id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
)
WITH CHECK (
  -- إنشاء وتعديل المطاعم مقتصر حصراً على مدير المنصة العام
  (current_setting('ordura.is_platform_admin', true) = 'true')
);
```

---

### هـ. سياسة العزل الصارم للجداول الأخرى (`branches`, `user_branch_assignments`, `security_audit_logs`):
```sql
-- سياسة الفروع
ALTER TABLE branches ENABLE ROW LEVEL SECURITY;
ALTER TABLE branches FORCE ROW LEVEL SECURITY;

CREATE POLICY branches_tenant_isolation_policy ON branches
FOR ALL
TO ordura_app
USING (
  (current_setting('ordura.is_platform_admin', true) = 'true')
  OR
  (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
)
WITH CHECK (
  (current_setting('ordura.is_platform_admin', true) = 'true')
  OR
  (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
);

-- سياسة إسناد الفروع
ALTER TABLE user_branch_assignments ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_branch_assignments FORCE ROW LEVEL SECURITY;

CREATE POLICY uba_tenant_isolation_policy ON user_branch_assignments
FOR ALL
TO ordura_app
USING (
  (current_setting('ordura.is_platform_admin', true) = 'true')
  OR
  (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
)
WITH CHECK (
  (current_setting('ordura.is_platform_admin', true) = 'true')
  OR
  (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
);

-- سياسة سجل التدقيق الأمني
ALTER TABLE security_audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE security_audit_logs FORCE ROW LEVEL SECURITY;

CREATE POLICY audit_tenant_isolation_policy ON security_audit_logs
FOR SELECT
TO ordura_app
USING (
  (current_setting('ordura.is_platform_admin', true) = 'true')
  OR
  (tenant_id = NULLIF(current_setting('ordura.current_tenant_id', true), '')::uuid)
);

-- إتاحة إدراج سجلات التدقيق للنظام
CREATE POLICY audit_insert_policy ON security_audit_logs
FOR INSERT
TO ordura_app
WITH CHECK (true);
```

---

### و. إلزامية تشغيل التطبيق والاختبارات بدور غير مميز (Non-Superuser Role Enforcement):
* **نتيجة الفحص الفعلي لقاعدة البيانات المحلية (`ordura_dev`):**
  - المستخدم الحالي المتصل: `postgres`.
  - الصلاحيات: `rolsuper = true` و `rolbypassrls = true`.
* **الخطر الحقيقي:** في محرك PostgreSQL، يتجاهل المستخدم الذي يمتلك `rolsuper` أو `rolbypassrls` كافة سياسات RLS تماماً حتى لو تم تفعيل `FORCE ROW LEVEL SECURITY`. وإذا نُفذت اختبارات عزل المستأجرين بهذا الحساب، فلن تكون الاختبارات حقيقية!
* **الحل المعتمد للإلزام الهندسي (Two-Role Architecture):**
  1. **دور الترحيلات ومالك الجداول (DDL Migration Role):**
     - الحساب `postgres` (أو دور مخصص `ordura_migrator`)؛ يُستخدم حصراً لتشغيل ترحيلات Alembic وإنشاء الجداول وتعديل المخطط.
  2. **دور تشغيل التطبيق والاختبارات (DML Application Role):**
     - إنشاء دور مخصص باسم `ordura_app` مجرد من أي امتيازات فائقة:
       ```sql
       -- يُنشأ في ترحيل Alembic الأول أو نص إعداد البيئة
       CREATE ROLE ordura_app WITH LOGIN PASSWORD 'ordura_app_dev_secure'
         NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;

       GRANT CONNECT ON DATABASE ordura_dev TO ordura_app;
       GRANT USAGE ON SCHEMA public TO ordura_app;
       GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO ordura_app;
       ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ordura_app;
       ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO ordura_app;
       ```
  3. **عزل بيئة الاختبارات:**
     - يتم ضبط جلسات عميل الاختبارات `httpx.AsyncClient` واختبارات الأمان لتعمل حصراً تحت اتصال الدور `ordura_app`.
     - هذا يضمن 100% أن أي محاولة استعلام دون سياق `tenant_id`، أو محاولة وصول عابر بين المستأجرين، ستخضع قسرياً لحكم RLS وتعيد **صفر صفوف** وتفشل كما هو مصمم!

---

## 5. مصفوفة الفهارس للأداء والقيود (Indexes Matrix)

| الجدول | اسم الفهرس | الأعمدة المكونة | النوع / الغرض |
| :--- | :--- | :--- | :--- |
| `tenants` | `idx_tenants_slug` | `slug` | B-Tree (Unique Constraint) |
| `branches` | `idx_branches_tenant_code` | `(tenant_id, code)` | B-Tree (Unique Constraint) |
| `branches` | `idx_branches_tenant_lookup` | `(tenant_id, is_active)` | B-Tree لتسريع استعلامات الفروع النشطة |
| `users` | `uq_users_lower_email` | `LOWER(email)` | B-Tree Unique (Global Email Uniqueness) |
| `users` | `idx_users_tenant_role` | `(tenant_id, role)` | B-Tree لفلترة مستخدمي المطعم حسب الدور |
| `user_branch_assignments` | `idx_user_branch_user` | `user_id` | B-Tree لجلب فروع المشرف فور تسجيل الدخول |
| `user_branch_assignments` | `idx_user_branch_branch` | `branch_id` | B-Tree لمعرفة مشرفي الفرع |
| `delivery_partners` | `idx_delivery_partners_code` | `code` | B-Tree Unique |
| `partner_api_credentials` | `idx_partner_cred_lookup` | `(key_prefix, is_active, is_revoked)` | B-Tree للتحقق اللحظي في بوابة الـ Webhooks |
| `branch_partner_mappings` | `idx_bpm_partner_store` | `(delivery_partner_id, external_store_id)` | B-Tree Unique (حظر إعادة الاستخدام قطعيًا) |
| `branch_partner_mappings` | `uq_bpm_single_active` | `(tenant_id, delivery_partner_id)` | Partial Unique (`WHERE is_active = true`) |
| `branch_partner_mappings` | `idx_bpm_branch_lookup` | `(branch_id, is_active)` | B-Tree لفحص ربط الفرع |
| `security_audit_logs` | `idx_audit_tenant_created` | `(tenant_id, created_at DESC)` | B-Tree لاستعراض السجل الزمني للمطعم |
| `security_audit_logs` | `idx_audit_actor_action` | `(actor_id, action, created_at DESC)` | B-Tree لتتبع نشاطات المستخدم أو الشريك |

