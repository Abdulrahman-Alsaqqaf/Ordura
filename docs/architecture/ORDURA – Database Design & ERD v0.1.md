# ORDURA – Database Design & ERD v0.1

> **وثيقة التصميم المفاهيمي والمنطقي والفيزيائي الشامل لقاعدة البيانات وعزل المستأجرين وصلاحيات الأدوار**  
> **الإصدار:** `0.1.6-draft` *(نسخة مسودة محدّثة بتصحيح تقني محدود لمعايير `Signed Context Assertion`: الفصل الصريح بين تغيير `Custom GUC` وبين تجاوز التفويض الموثوق داخل PostgreSQL دون مسار احتياطي إلى القيم الخام)*  
> **تاريخ الإنشاء:** `2026-11-28` | **تاريخ آخر مراجعة تصحيحية:** `2026-12-04`  
> **المحرك المستهدف:** `PostgreSQL 18.4` (`SQLAlchemy 2.0 Async` / `asyncpg` / `Alembic 1.14+`)  
> **حالة الوثيقة:** `Draft – Pending PoC Verification` — تظل مسودة غير معتمدة للتنفيذ الفيزيائي لحين تشغيل واجتياز اختبارات إثبات المفهوم (`POC-01` إلى `POC-04`) وبوابة الفحص الحي؛ لا تعدّل هذه الوثيقة أي كود أو ترحيل أو قاعدة بيانات قائمة.

> [!IMPORTANT]
> **دليل حالات العناصر ومستويات الإثبات المعتمد في هذه الوثيقة:**
> - **`IMPLEMENTED`** — منفّذ فعلياً في `backend/app/models/` وترحيل `001_initial_phase1_schema.py` ومغطى باختبارات المرحلة الأولى فقط (`33/33`).
> - **`APPROVED DECISION`** — قرار معماري أو تصميمي معتمد رسمياً (`v0.3.1.1`, `v0.1.2`, `ADR-001..006`, أو قرارات `B-1..B-3` والتطبيع)، لكن لم يُكتب كوده بعد.
> - **`PLANNED`** — جدول أو قيد مقرر تنفيذه في المرحلة الثانية بموجب قرار معتمد.
> - **`PROPOSED (Pending PoC)`** — آلية فيزيائية مقترحة في هذا الـ `ERD` **لم تُنفَّذ ولم تُختبر عملياً بعد**، ويُشترط اجتياز اختبار `PoC` الخاص بها قبل اعتمادها في ترحيلات `Alembic`.
> - **`OPEN DECISION`** — مسألة عمل أو تفصيل عقدي/أمني غير محسوم وُثّق صراحةً دون افتراض مسبق (`OD-01` إلى `OD-08`).

---

## 1. Purpose, Scope & Source Authority

### 1.1 الغرض والنطاق
تضع هذه الوثيقة المخطط المرجعي الكامل لقاعدة بيانات منصة **ORDURA** عبر دمج خط الأساس المنفّذ في المرحلة الأولى مع متطلبات المرحلة الثانية لوحدات **الهوية وربط الشركاء (`IAM & Partner Mapping`)**، و**أصناف المطعم الأساسية (`Menu Items`)**، و**خط استقبال البيانات والمهام الدائمة (`Ingestion & Durable Queue`)**، و**نواة الطلبات الموحدة (`Order Core`)**، تمهيداً للانتقال المنضبط — بعد اجتياز اختبارات `PoC` — إلى تحديث نماذج `SQLAlchemy 2.0` وإنشاء ترحيلات `Alembic` وعقود `API Contracts`.

**خارج نطاق هذه الوثيقة:**
- تعديل أي نموذج `SQLAlchemy` أو ترحيل `Alembic` أو تنفيذ جمل `DDL / SQL` على `PostgreSQL`.
- ميزة تقييمات ومراجعات العملاء (`Customer Ratings & Reviews`) — مؤجلة رسمياً بقرار `B-2` (`APPROVED DECISION`).
- تصنيفات القوائم (`item_categories`) ومطابقة أصناف الشركاء (`partner_item_mappings`) ومزامنة قوائم المنصات الخارجية — مؤجلة بقرار `B-3` (`APPROVED DECISION`).
- الجداول التجميعية المسبقة للتحليلات (`Pre-aggregated Rollups`) — مؤجلة بموجب `ADR-005` (`APPROVED DECISION`).

### 1.2 تسلسل المرجعيات الحاكمة (`Source Authority Hierarchy`)
عند أي تعارض لفظي بين مسودات المشروع المبكرة والوثائق المعتمدة حديثاً، تلتزم هذه الوثيقة بترتيب الحجية التنازلي التالي دون تعديل أيٍّ من المرجعيتين الأوليين:

1. **`ORDURA – Ingestion Pipeline v0.3.1.1`** ([ORDURA_Ingestion_Pipeline_v0.3.1.1.docx](../../ORDURA_Ingestion_Pipeline_v0.3.1.1.docx)) — المرجع الأعلى لاستقبال البيانات، طابور المهام في PostgreSQL، العقود (`Lease`/`Heartbeat`/`CAS`), الانتظار (`WAITING_FOR_ORDER`), الاحتفاظ (`90d` / `1y`), والـ `Replay`، وتعديلات `v1.2` في القسم `§16.1`.
2. **`ORDURA – Backend Architecture & Project Structure v0.1.2`** ([ORDURA – Backend Architecture & Project Structure v0.1.md](./ORDURA%20%E2%80%93%20Backend%20Architecture%20%26%20Project%20Structure%20v0.1.md)) — المرجع المعتمد لحدود الوحدات، مالك الكتابة الوحيد (`Single Write Owner`), حدود المعاملات (`T1`/`T1r`/`TC`/`HB`/`TP`/`TPr`/`T2`/`TF`/`TR`/`TM`), مصانع الجلسات، وأدوار PostgreSQL الأربعة وضمان `T45`.
3. **`Canonical Order Model v1.1` مقترناً بتعديلات `v1.2` في `Pipeline §16.1`** ([ORDURA — النموذج الموحّد للطلب (Canonical Order Model) v1.1(1).docx](../../ORDURA%20%E2%80%94%20%D8%A7%D9%84%D9%86%D9%85%D9%88%D8%B0%D8%AC%20%D8%A7%D9%84%D9%85%D9%88%D8%AD%D9%91%D8%AF%20%D9%84%D9%84%D8%B7%D9%84%D8%A8%20(Canonical%20Order%20Model)%20v1.1(1).docx)).
4. **سجلات القرارات المعمارية المعتمدة:** [ADR-001](../decisions/ADR-001-platform-scope-and-core-stack.md) إلى [ADR-006](../decisions/ADR-006-durable-pg-queue-and-tenant-integration.md) والقرارات المعتمدة لهذه النسخة (`B-1`, `B-2`, `B-3` وقرارات التطبيع).
5. **خط الأساس الفيزيائي للمرحلة الأولى:** الكود الفعلي في `backend/app/models/` وترحيل [001_initial_phase1_schema.py](../../alembic/versions/2026_11_14_1632-314d8a6057e6_001_initial_phase1_schema.py) وجرد الاكتشاف المسبق (`ORDURA – Database Discovery & Existing Schema Inventory`).

> [!NOTE]
> الاختبارات الـ `33` المجتازة حالياً في `tests/` تغطي شرائح المرحلة الأولى (`1.1`–`1.4`) فقط، **ولا تُعد بأي حال إثباتاً** لاختبارات المرحلة الثانية (`T01`–`T53`) أو فحوص الثوابت (`I1`–`I10`) أو اختبارات إثبات المفهوم (`POC-01`–`POC-04`) التي لم تُنفَّذ بعد.

---

## 2. Existing Schema Baseline

### 2.1 جرد الجداول المنفذة حالياً في الكود والترحيل `001` (`IMPLEMENTED`)
يحتوي المخطط المنفذ حالياً في الترحيل `314d8a6057e6` على **8 جداول نطاقية** + جدول `alembic_version`:

| الجدول المنفذ | ملف النموذج (`backend/app/models/`) | وضع `RLS` الحالي | وضع البقاء أو التحديث في `ERD v0.1` |
| :--- | :--- | :--- | :--- |
| `tenants` | [tenant.py](../../backend/app/models/tenant.py) | `ENABLE` + `FORCE` | **`IMPLEMENTED` (يبقى)** — يُضاف له مشغل تحديث `updated_at` وتصحيح `ORM cascade`. |
| `branches` | [branch.py](../../backend/app/models/branch.py) | `ENABLE` + `FORCE` | **`IMPLEMENTED` (يبقى)** — يحافظ على `uq_branches_tenant_id (tenant_id, id)` للمفاتيح المركبة. |
| `users` | [user.py](../../backend/app/models/user.py) | `ENABLE` + `FORCE` | **`IMPLEMENTED` (يبقى + حارس دور)** — يُضاف له مشغل `trg_users_role_permission_guard` لمنع التحويل إلى `BRANCH_SUPERVISOR` بوجود صلاحيات نطاقية ممنوحة. |
| `user_branch_assignments` | [user_branch_assignment.py](../../backend/app/models/user_branch_assignment.py) | `ENABLE` + `FORCE` | **`IMPLEMENTED` (يبقى)** — محمي بالمفتاحين المركبين `fk_user_branch_user` و`fk_user_branch_branch`. |
| `delivery_partners` | [delivery_partner.py](../../backend/app/models/delivery_partner.py) | غير مفعّل | **`IMPLEMENTED` (يُصلَّد أمنياً)** — يمثل كيان المصدر (`source_id`)؛ يُفعَّل عليه `ENABLE + FORCE RLS` مع سياسات قراءة صريحة للتطبيق والعمال وتقييد التعديل بمدير المنصة. |
| `partner_api_credentials` | [partner_api_credential.py](../../backend/app/models/partner_api_credential.py) | غير مفعّل | **`IMPLEMENTED` (موروث مجمد قيد الترحيل — `DEPRECATED`)** — لا يُحذف قبل الفحص الفعلي للبيانات؛ تُسحب عنه **كافة** صلاحيات أدوار التشغيل والـ `Definer` (`NONE` في مصفوفة الصلاحيات). |
| `branch_partner_mappings` | [branch_partner_mapping.py](../../backend/app/models/branch_partner_mapping.py) | `ENABLE` + `FORCE` | **`IMPLEMENTED` -> `PLANNED UPDATE`** — يُرقّى عبر مسار آمن رباعي المراحل (`Expand -> Backfill -> Validate -> Contract`) ليرتبط بـ `(tenant_id, integration_id)` مع إلغاء `uq_branch_partner_active_tenant` وإزالة `ordura.current_partner_id`. |
| `security_audit_logs` | [security_audit_log.py](../../backend/app/models/security_audit_log.py) | `ENABLE` + `FORCE` | **`IMPLEMENTED` (يُصلَّد أمنياً)** — سحب شامل ثم إعادة منح `SELECT, INSERT` فقط مع إضافة مشغل منع `TRUNCATE`. |
| `alembic_version` | يدار عبر [alembic/env.py](../../alembic/env.py) | غير مفعّل | **`IMPLEMENTED` (تقني)** — مقتصر على `ordura_migrator` فقط؛ `NONE` لكافة الأدوار الأخرى و`PUBLIC`. |

### 2.2 الفجوات الثماني المرصودة في خط الأساس وخطة معالجتها في هذا الـ `ERD`
1. **تعارض `ORM cascade="all, delete-orphan"` مع `ON DELETE RESTRICT`:** معالَج في القسم `6.3` و`11.3` بإزالة `delete-orphan` وتفعيل `passive_deletes=True` على العلاقات المحمية بـ `RESTRICT`.
2. **غياب تحديث تلقائي لعمود `updated_at` عند `UPDATE`:** معالَج في القسم `7.4` عبر دالة مشغل موحدة تعتمد `clock_timestamp()` (`PROPOSED`).
3. **اتساع صلاحيات `ordura_app` على `delivery_partners` و`partner_api_credentials` وغياب `RLS` عنهما:** معالَج في القسم `9.2`–`9.4` عبر سحب شامل لكافة الصلاحيات ثم المنح الانتقائي وتفعيل `FORCE RLS`.
4. **وراثة `ordura_app` صلاحيات تلقائية بسبب `ALTER DEFAULT PRIVILEGES` في الترحيل `001`:** معالَج في القسم `9.2` باستخدام `FOR ROLE` لكل منشئ كائنات وعلى المستويين العالمي والمخططي (`Schema-Scoped` & `Global`).
5. **بقاء صلاحية `TRUNCATE` متاحة تتجاوز مشغل `FOR EACH ROW` على الجداول التراكمية:** معالَج في القسم `7.4` و`9.2` بسحب `TRUNCATE` وإضافة مشغل `BEFORE TRUNCATE FOR EACH STATEMENT`.
6. **قيد `uq_branch_partner_active_tenant` المانع لربط أكثر من فرع نشط لنفس المؤسسة والمصدر:** يُستبدل في القسم `5.1` و`7.1` و`11.2` لدعم تعدد الفروع تحت `Integration`.
7. **الاعتماد على `ordura.current_partner_id` العابر للمؤسسات في سياسة `branch_partner_mappings`:** أُزيل بالكامل من التصميم المستهدف لصالح `ordura.current_tenant_id` (`القسم 9.4`).
8. **عدم التحقق الفعلي من خلو قاعدة البيانات الحية في الفحص السابق:** صُممت خطة الترحيل في القسم `11` على افتراض وجود بيانات فعلية وفق نمط `Verify -> Expand -> Backfill -> Validate -> Contract`.

---

## 3. Conceptual ERD

يضم المخطط المستهدف **24 جدولاً نطاقياً نشطاً** (`7` جداول قائمة ومحدّثة من المرحلة الأولى + **`17` جدولاً نطاقياً جديداً كلياً** في المرحلة الثانية)، موزعة على ثلاث وحدات كاتبة مستقلة (`Single Write Owner`) دون أي جدول مشترك الكتابة، بالإضافة إلى جدول المرحلة الأولى الموروث المجمد قيد الترحيل (`partner_api_credentials` — غير نشط تشغيلياً) والجدول التقني لإدارة الترحيلات (`alembic_version` — مستثنى من عدّ جداول المجال). يفصل المخطط `CanonicalEvent` كجسم `JSONB` داخل مهمة `APPLY_EVENT`، ويفصل واجهة وجود الطلب العابرة للمؤسسات تحت مالك مستقل (`ordura_definer_releaser`) عن واجهة تنفيذ `T2` المقيدة بمؤسسة واحدة (`ordura_definer_order_core`)، ويفك الارتباط المرجعي (`No FK` — `D17`) بين `Order Core` الدائم وجداول `Ingestion`:

### 3.1 ملخص العدّ الفعلي الموحد للجداول (`Verified Table Count Reconciliation`)

| الفئة | العدد | أسماء الجداول الفيزيائية بالضبط |
| :--- | :---: | :--- |
| **أ. جداول المرحلة الأولى الباقية/المحدّثة في موقعها (`Active Phase 1 Domain Tables`)** | **`7`** | `tenants`, `branches`, `users`, `user_branch_assignments`, `delivery_partners`, `security_audit_logs` *(6 قائمة مع تصليد)* + `branch_partner_mappings` *(1 قائم يُرقّى في موقعه عبر `ALTER TABLE`)* |
| **ب. جداول المجال الجديدة كلياً في المرحلة الثانية (`New Phase 2 Domain Tables`)** | **`17`** | **1.** `permissions` · **2.** `user_permissions` · **3.** `integrations` · **4.** `integration_credentials` · **5.** `menu_items` *(5 في نطاق `IAM & Catalog`)*<br>**6.** `source_status_mapping_versions` · **7.** `source_status_mapping_entries` · **8.** `source_configs` · **9.** `raw_events` · **10.** `processing_jobs` · **11.** `job_attempt_history` · **12.** `ingestion_audit_logs` *(7 في نطاق `Ingestion`)*<br>**13.** `orders` · **14.** `order_items` · **15.** `order_status_history` · **16.** `order_content_revisions` · **17.** `order_content_revision_items` *(5 في نطاق `Order Core`)* |
| **إجمالي جداول المجال النشطة المستهدفة (`Total Active Domain Tables`)** | **`24`** | `7 + 17 = 24` جدولاً نطاقياً نشطاً (مطابق لمخططات `Mermaid` في `§3` و`§4.1`–`§4.4` وقاموس `§5` ومصفوفتي `§9.3` و`§9.4`). |
| **ج. جداول خارج العدّ النطاقي النشط (`Quarantined Legacy & Technical`)** | — | • `partner_api_credentials`: جدول موروث من المرحلة الأولى (`DEPRECATED / QUARANTINED` بصلاحية `NONE`، لا يُحذف قبل استكمال التحقق).<br>• `alembic_version`: جدول تقني لـ `Alembic` مملوك لـ `ordura_migrator` (لا يُحتسب ضمن جداول المجال). |

```mermaid
flowchart LR
    subgraph IAM["1. IAM, Tenants, Permissions & Partner Mapping (Write Owner: IAM)"]
        T["tenants<br/>[IMPLEMENTED]"]
        B["branches<br/>[IMPLEMENTED]"]
        U["users + permissions<br/>+ user_permissions + assignments"]
        DP["delivery_partners (Sources)<br/>[IMPLEMENTED + FORCE RLS]"]
        INT["integrations +<br/>integration_credentials<br/>[PLANNED - AES-256-GCM]"]
        PAU["Narrow Pre-Auth Lookup Fn<br/>(Owner: ordura_definer_auth)<br/>[PROPOSED - Pending PoC]"]
        BPM["branch_partner_mappings<br/>[PLANNED UPDATE -> integration_id]"]
        MI["menu_items<br/>[PLANNED - Tenant Catalog]"]
        SAL["security_audit_logs<br/>[IMPLEMENTED]"]
    end

    subgraph ING["2. Ingestion & Durable Job Queue (Write Owner: Ingestion)"]
        SC["source_configs +<br/>source_status_mapping_versions/entries<br/>[PLANNED - Immutable Versions]"]
        RE["raw_events (BYTEA 90d)<br/>[PLANNED]"]
        PJ["processing_jobs<br/>(Includes CanonicalEvent JSONB 1y)<br/>[PLANNED]"]
        JAH["job_attempt_history (1y)<br/>[PLANNED]"]
        IAL["ingestion_audit_logs (TM Only)<br/>[PLANNED]"]
    end

    subgraph OC["3. Order Core & State Engine (Write Owner: Order Core)"]
        T2GW["Narrow T2 Execution Gateway<br/>(Owner: ordura_definer_order_core)<br/>[PROPOSED - Pending PoC]"]
        ORD["orders (Permanent)<br/>[PLANNED - No Ratings]"]
        OI["order_items (Snapshot)<br/>[PLANNED]"]
        OSH["order_status_history (Append-Only)<br/>[PLANNED]"]
        OCR["order_content_revisions +<br/>order_content_revision_items<br/>[PLANNED - Gapless I10]"]
        OEI["Narrow 4-Col Order Existence Fn<br/>(Owner: ordura_definer_releaser)<br/>[PROPOSED - Pending PoC]"]
    end

    subgraph RO["4. Read-Only Analytical Consumers"]
        AN["Analytics & Operational BI<br/>(Direct Indexed SQL - ADR-005)"]
        ML["ML Forecasting & Promo Engine"]
    end

    T --> B
    T --> U
    T --> INT
    T --> MI
    DP --> INT
    INT --> PAU
    INT --> BPM
    B --> BPM

    DP --> SC
    INT -->|"Composite FK"| RE
    RE -->|"Composite FK (IN-1)"| PJ
    PJ -->|"Composite FK"| JAH

    PJ -.->|"T2 via ordura_worker_apply (T45)"| T2GW
    T2GW --> ORD
    T2GW --> OI
    T2GW --> OSH
    T2GW --> OCR
    B -->|"Composite FK (tenant_id, branch_id)"| ORD
    INT -->|"Composite FK (tenant_id, source_id, integration_id)"| ORD
    ORD --> OI
    ORD --> OSH
    ORD --> OCR
    MI -.->|"Optional Composite FK (B-3)"| OI

    ORD -->|"4 key cols ONLY"| OEI
    OEI -.->|"Read by Releaser (ordura_worker_queue)"| PJ
    OSH -.->|"UUID Traceability ONLY - NO FK (D17)"| RE
    OSH -.->|"UUID Traceability ONLY - NO FK (D17)"| PJ
    OCR -.->|"UUID Traceability ONLY - NO FK (D17)"| RE
    IAL -.->|"Copied UUIDs - NO FK (§12.4)"| PJ

    ORD --> AN
    OI --> AN
    OSH --> AN
    ORD --> ML
    OI --> ML
```

---

## 4. Logical ERD

توضح المخططات الأربعة التالية البنية العلائقية المنطقية المفصلة لكل نطاق على حدة:

### 4.1 المستخدمون، إسناد الفروع، والصلاحيات النطاقية (`Users, Assignments & Granular Permissions`)

```mermaid
erDiagram
    tenants ||--o{ users : "owns (NULL for PLATFORM_SUPER_ADMIN)"
    tenants ||--o{ branches : "owns"
    users ||--o{ user_branch_assignments : "(tenant_id, user_id)"
    branches ||--o{ user_branch_assignments : "(tenant_id, branch_id)"
    users ||--o{ user_permissions : "target user (Forbidden if BRANCH_SUPERVISOR)"
    users |o--o{ user_permissions : "granted_by_user_id (Same Tenant or SuperAdmin)"
    permissions ||--o{ user_permissions : "defines capability"
    tenants ||--o{ security_audit_logs : "scopes (NULLable)"

    users {
        uuid id PK
        uuid tenant_id FK "NULL iff PLATFORM_SUPER_ADMIN; UQ(tenant_id, id)"
        varchar email "UQ LOWER(email)"
        varchar hashed_password "Argon2id"
        varchar full_name
        varchar phone "NULLable"
        varchar role "Guarded on downgrade to BRANCH_SUPERVISOR"
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    user_branch_assignments {
        uuid id PK
        uuid tenant_id FK
        uuid user_id FK "Composite FK -> users(tenant_id, id)"
        uuid branch_id FK "Composite FK -> branches(tenant_id, id)"
        timestamptz assigned_at
    }

    permissions {
        uuid id PK
        varchar code UK "CHECK in 3 ingestion permissions"
        text description
        timestamptz created_at
    }

    user_permissions {
        uuid id PK
        uuid tenant_id FK "Matches user.tenant_id via Trigger"
        uuid user_id FK "UQ(user_id, permission_id)"
        uuid permission_id FK
        uuid granted_by_user_id FK "Verified SuperAdmin or same-tenant Admin"
        timestamptz granted_at
    }

    security_audit_logs {
        uuid id PK
        uuid tenant_id FK "NULLable"
        varchar actor_type
        varchar actor_id
        inet ip_address
        varchar user_agent
        varchar action
        varchar resource_type
        varchar resource_id
        varchar status "CHECK SUCCESS | FAILURE | WARNING"
        jsonb details
        timestamptz created_at
    }
```

### 4.2 المؤسسات، الفروع، الأصناف، وتكاملات الشركاء (`IAM, Menu Items & Partner Mapping`)

```mermaid
erDiagram
    tenants ||--o{ branches : "1:N"
    tenants ||--o{ integrations : "1:N (multiple allowed per source)"
    delivery_partners ||--o{ integrations : "1:N (source_id)"
    integrations ||--o{ integration_credentials : "1:N (Overlapping Key Rotation)"
    integrations ||--o{ branch_partner_mappings : "1:N (tenant_id, integration_id)"
    branches ||--o{ branch_partner_mappings : "1:N (tenant_id, branch_id)"
    tenants ||--o{ menu_items : "1:N (Tenant Catalog)"

    tenants {
        uuid id PK
        varchar name
        varchar slug UK
        varchar commercial_registration "NULLable"
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    branches {
        uuid id PK "UQ(tenant_id, id)"
        uuid tenant_id FK "UQ(tenant_id, code)"
        varchar name
        varchar code
        varchar city
        varchar district "NULLable"
        numeric latitude "NUMERIC(9,6) NULLable"
        numeric longitude "NUMERIC(9,6) NULLable"
        varchar phone "NULLable"
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    delivery_partners {
        uuid id PK "Referenced as source_id; FORCE RLS"
        varchar name
        varchar code UK
        varchar adapter_name
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    integrations {
        uuid id PK "UQ(tenant_id, id) & UQ(tenant_id, source_id, id)"
        uuid tenant_id FK
        uuid source_id FK "-> delivery_partners(id)"
        boolean is_active
        boolean clock_skew_suspected "Default false (v1.1 s10)"
        timestamptz created_at
        timestamptz updated_at
    }

    integration_credentials {
        uuid id PK
        uuid tenant_id FK
        uuid integration_id FK "Composite FK -> integrations(tenant_id, id)"
        varchar key_prefix UK "Non-empty public identifier"
        bytea encrypted_signing_secret "AES-256-GCM >= 32 bytes"
        bytea encryption_nonce "CHECK 12 bytes"
        integer kek_version "CHECK >= 1"
        boolean is_active
        boolean is_revoked
        timestamptz revoked_at "NULLable"
        timestamptz expires_at "NULLable"
        timestamptz created_at
        timestamptz rotated_at "NULLable"
    }

    branch_partner_mappings {
        uuid id PK
        uuid tenant_id FK
        uuid branch_id FK "Composite FK -> branches(tenant_id, id)"
        uuid integration_id FK "Composite FK -> integrations(tenant_id, id)"
        varchar external_store_id "UQ(integration_id, external_store_id)"
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    menu_items {
        uuid id PK "UQ(tenant_id, id)"
        uuid tenant_id FK
        varchar name "CHECK non-empty"
        text description "NULLable"
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }
```

### 4.3 خط استقبال البيانات، الطابور الدائم، وإصدارات التحويل (`Ingestion Pipeline`)

```mermaid
erDiagram
    delivery_partners ||--o| source_configs : "1:1 per source"
    delivery_partners ||--o{ source_status_mapping_versions : "1:N immutable versions"
    source_status_mapping_versions ||--o| source_configs : "active_mapping_version (Composite FK)"
    source_status_mapping_versions ||--o{ source_status_mapping_entries : "1:N (source_id, mapping_version)"
    integrations ||--o{ raw_events : "(tenant_id, source_id, integration_id)"
    raw_events ||--|{ processing_jobs : "1 PARSE_RAW + 0..N APPLY_EVENT"
    processing_jobs ||--o{ job_attempt_history : "1:N attempts (1 SUCCEEDED max)"
    tenants ||--o{ ingestion_audit_logs : "scopes TM manual actions"
    users ||--o{ ingestion_audit_logs : "actor_user_id (Tenant/SuperAdmin verified)"

    source_status_mapping_versions {
        uuid id PK
        uuid source_id FK "UQ(source_id, mapping_version)"
        integer mapping_version "CHECK >= 1; Immutable"
        uuid published_by_user_id FK "NULLable"
        text notes "NULLable"
        timestamptz published_at
    }

    source_status_mapping_entries {
        uuid id PK
        uuid source_id FK
        integer mapping_version FK "Composite FK -> versions"
        text source_status_raw "CHECK non-empty; UQ per version"
        varchar canonical_status "CHECK in 7 v1.1 statuses"
        timestamptz created_at
    }

    source_configs {
        uuid id PK
        uuid source_id UK "FK -> delivery_partners(id)"
        integer active_mapping_version FK "Composite FK -> versions"
        varchar freshness_mode "CHECK VERSION | UPDATED_AT"
        boolean require_freshness_token
        boolean latest_snapshot_guaranteed
        varchar declared_timezone "NULLable"
        integer max_future_skew_seconds "CHECK >= 0"
        integer max_past_placed_skew_seconds "CHECK >= 0"
        integer late_arrival_warn_seconds "CHECK >= 0"
        integer skew_monitor_window_size "CHECK >= 1"
        bigint skew_alert_upper_ms "CHECK > 0"
        bigint skew_alert_lower_ms "CHECK < 0"
        timestamptz created_at
        timestamptz updated_at
    }

    raw_events {
        uuid id PK "UQ(tenant_id, id)"
        uuid tenant_id FK
        uuid source_id FK
        uuid integration_id FK "UQ(integration_id, signature_fingerprint)"
        bytea raw_payload "Purged to NULL after 90d"
        char payload_sha256 "CHECK 64 hex"
        integer payload_size_bytes "CHECK 0..262144"
        jsonb filtered_headers "CHECK object"
        char signature_fingerprint "CHECK 64 hex"
        varchar adapter_version "NULLable"
        varchar derived_state "CHECK in 5 states"
        varchar final_reason "Coupled to REJECTED"
        integer succeeded_jobs_count "CHECK >= 0"
        integer rejected_jobs_count "CHECK >= 0"
        integer cancelled_jobs_count "CHECK >= 0"
        timestamptz received_at
        timestamptz payload_purged_at "Coupled to raw_payload IS NULL"
        timestamptz updated_at
    }

    processing_jobs {
        uuid id PK "UQ(tenant_id, id)"
        uuid tenant_id FK
        uuid source_id FK
        uuid integration_id FK
        uuid raw_event_id FK "Composite FK -> raw_events(tenant_id, id)"
        varchar job_type "CHECK PARSE_RAW | APPLY_EVENT"
        integer event_ordinal "UQ(raw_event_id, event_ordinal) for APPLY_EVENT"
        varchar state "CHECK in 7 lifecycle states"
        timestamptz run_at
        integer attempt_no "CHECK >= 0"
        integer failed_attempts "CHECK 0..5"
        integer replay_generation "CHECK >= 0"
        smallint release_count "CHECK 0..1"
        timestamptz released_at "Coupled to release_count = 1"
        timestamptz expires_at "Required iff WAITING_FOR_ORDER"
        uuid attempt_token "Non-null iff RUNNING"
        varchar locked_by "Non-null iff RUNNING"
        timestamptz lease_expires_at "Non-null iff RUNNING"
        varchar ordering_key "Non-null iff APPLY_EVENT"
        varchar external_order_id "Non-null iff APPLY_EVENT"
        jsonb canonical_event "NOT NULL object iff APPLY_EVENT"
        varchar adapter_version "NULLable"
        integer mapping_version_used "CHECK >= 1 NULLable"
        varchar last_outcome "CHECK in allowed outcomes"
        varchar reason_code "MALFORMED_JSON -> REJECTED"
        uuid order_id "NO FK (Traceability)"
        timestamptz terminal_at "Non-null iff terminal state"
        timestamptz created_at
        timestamptz updated_at
    }

    job_attempt_history {
        uuid id PK
        uuid tenant_id FK
        uuid job_id FK "Composite FK -> processing_jobs(tenant_id, id)"
        integer attempt_no "CHECK >= 1; UQ(job_id, attempt_no)"
        uuid attempt_token
        varchar worker_id "CHECK non-empty"
        timestamptz started_at
        timestamptz finished_at "Coupled to outcome IS NOT NULL"
        varchar outcome "CHECK in 7 outcomes; Partial UQ SUCCEEDED"
        varchar error_code "NULLable"
        integer mapping_version_used "CHECK >= 1 NULLable"
    }

    ingestion_audit_logs {
        uuid id PK
        uuid tenant_id FK
        uuid actor_user_id FK "Verified Tenant Admin or SuperAdmin"
        varchar actor_role "CHECK SUPER_ADMIN | RESTAURANT_ADMIN"
        varchar action "CHECK REPLAY | RESOLVE_REVIEW"
        uuid job_id "Copied UUID - NO FK"
        uuid raw_event_id "Copied UUID - NO FK"
        varchar job_type "CHECK APPLY_EVENT if REPLAY"
        integer replay_generation_after "Required if REPLAY"
        varchar state_before "CHECK REJECTED | NEEDS_REVIEW"
        varchar state_after "CHECK QUEUED | CANCELLED"
        varchar prior_review_reason "NULLable"
        text actor_reason "CHECK non-empty"
        timestamptz created_at
    }
```

### 4.4 نواة الطلبات وسجل الحالات ونسخ المحتوى المنقحة (`Order Core`)

```mermaid
erDiagram
    branches ||--o{ orders : "(tenant_id, branch_id)"
    integrations ||--o{ orders : "(tenant_id, source_id, integration_id)"
    orders ||--|{ order_items : "(tenant_id, order_id)"
    menu_items |o--o{ order_items : "Optional (tenant_id, menu_item_id)"
    orders ||--|{ order_status_history : "(tenant_id, order_id) Append-Only"
    users |o--o{ order_status_history : "actor_user_id (Same-Tenant verified iff STAFF)"
    orders ||--o{ order_content_revisions : "(tenant_id, order_id) Gapless I10"
    order_content_revisions ||--|{ order_content_revision_items : "(tenant_id, revision_id) Append-Only"

    orders {
        uuid id PK "UQ(tenant_id, id)"
        uuid tenant_id FK "Immutable"
        uuid branch_id FK "Immutable"
        uuid source_id FK "Immutable"
        uuid integration_id FK "Immutable"
        varchar external_order_id "Immutable; CHECK non-empty"
        timestamptz placed_at "Immutable"
        bigint source_version "CHECK >= 1; num_nonnulls <= 1"
        timestamptz source_updated_at "num_nonnulls <= 1"
        timestamptz received_at
        timestamptz updated_at
        varchar status "CHECK in 7 v1.1 statuses"
        text source_status_raw "NULLable"
        timestamptz status_event_time
        timestamptz status_received_at
        varchar status_origin "CHECK SOURCE | STAFF"
        boolean status_conflict
        char currency "Immutable; CHECK ISO-4217"
        numeric total_amount "CHECK >= 0"
        numeric subtotal_amount "CHECK >= 0 NULLable"
        numeric discount_total "CHECK >= 0 NULLable"
        numeric delivery_fee "CHECK >= 0 NULLable"
        numeric tax_total "CHECK >= 0 NULLable"
        timestamptz cancelled_at "NULLable"
        text cancel_reason_raw "NULLable"
        char content_hash "CHECK 64 hex"
        smallint content_hash_version "CHECK >= 1"
        boolean has_quality_warning
        jsonb source_extras "CHECK object <= 16KB"
    }

    order_items {
        uuid id PK
        uuid tenant_id FK
        uuid order_id FK "Composite FK -> orders(tenant_id, id)"
        integer line_no "CHECK >= 1; UQ(order_id, line_no)"
        varchar external_item_id "NULLable"
        varchar item_name "CHECK non-empty"
        text item_description "NULLable"
        numeric unit_price "CHECK >= 0"
        integer quantity "CHECK > 0"
        numeric line_total "CHECK >= 0"
        jsonb options "CHECK array NULLable"
        uuid menu_item_id FK "Optional Composite FK -> menu_items"
    }

    order_status_history {
        uuid id PK
        uuid tenant_id FK
        uuid order_id FK "UQ(tenant_id, order_id, dedup_key)"
        varchar origin "CHECK SOURCE | STAFF"
        uuid actor_user_id FK "Same-Tenant Staff Guard"
        varchar status "CHECK in 7 statuses"
        varchar previous_status "CHECK in 7 statuses NULLable"
        text source_status_raw "Non-empty iff SOURCE"
        integer mapping_version "Non-null >= 1 iff SOURCE"
        text external_event_id "Coupled to EXTERNAL_EVENT_ID"
        text dedup_key "CHECK non-empty"
        varchar dedup_key_type "CHECK 2 types"
        timestamptz event_time
        timestamptz received_at
        bigint clock_skew_ms
        boolean applied
        varchar transition_kind "CHECK NORMAL | SKIPPED_STATES"
        varchar ignored_reason "CHECK in 6 reasons"
        uuid raw_event_id "NO FK (D17)"
        uuid job_id "NO FK (v1.2 D17)"
    }

    order_content_revisions {
        uuid id PK "UQ(tenant_id, id)"
        uuid tenant_id FK
        uuid order_id FK "UQ(order_id, revision_no)"
        integer revision_no "Gapless >= 1 enforced under L2"
        char currency "CHECK ISO-4217"
        numeric total_amount "CHECK >= 0"
        numeric subtotal_amount "CHECK >= 0 NULLable"
        numeric discount_total "CHECK >= 0 NULLable"
        numeric delivery_fee "CHECK >= 0 NULLable"
        numeric tax_total "CHECK >= 0 NULLable"
        char content_hash "CHECK 64 hex"
        smallint content_hash_version "CHECK >= 1"
        bigint source_version "CHECK >= 1; num_nonnulls <= 1"
        timestamptz source_updated_at "num_nonnulls <= 1"
        uuid raw_event_id "NO FK (D17)"
        uuid job_id "NO FK (D17)"
        timestamptz replaced_at
    }

    order_content_revision_items {
        uuid id PK
        uuid tenant_id FK
        uuid revision_id FK "Composite FK -> revisions(tenant_id, id)"
        integer line_no "CHECK >= 1; UQ(revision_id, line_no)"
        varchar external_item_id "NULLable"
        varchar item_name "CHECK non-empty"
        text item_description "NULLable"
        numeric unit_price "CHECK >= 0"
        integer quantity "CHECK > 0"
        numeric line_total "CHECK >= 0"
        jsonb options "CHECK array NULLable"
        uuid menu_item_id "NULLable plain UUID snapshot"
    }
```

---

## 5. Physical Tables & Columns Dictionary

تُستخدم التسمية الفيزيائية القياسية `snake_case` بصيغة الجمع لكافة الجداول في المخطط `public`، مع توليد المفاتيح الأساسية عبر `gen_random_uuid()` والطوابع الزمنية بتوقيت `TIMESTAMPTZ` عبر `clock_timestamp()` (`D15`). كل قيد قيم مذكور أدناه مفروض فيزيائياً في قاعدة البيانات عبر قيد مسمّى في القسم `7.3` أو مشغل في القسم `7.4`.

---

### 5.1 نطاق `IAM, Tenants, Permissions & Menu Catalog` (المالك الوحيد للكتابة: `IAM & Partner Mapping`)

#### الجداول الستة القائمة بدون تغيير في أعمدتها (`IMPLEMENTED`)
1. **`tenants`** (`IMPLEMENTED` — 7 أعمدة: `id`, `name`, `slug`, `commercial_registration`, `is_active`, `created_at`, `updated_at`) — مالك الكتابة: `IAM` (`PLATFORM_SUPER_ADMIN`)؛ القراءة: `IAM` و`Analytics` ضمن `RLS`.
2. **`branches`** (`IMPLEMENTED` — 12 عموداً: `id`, `tenant_id`, `name`, `code`, `city`, `district`, `latitude`, `longitude`, `phone`, `is_active`, `created_at`, `updated_at`) — مالك الكتابة: `IAM`؛ القراءة: `IAM`، `Branch Resolver` في `T2`، `Order Query`، `Analytics`، `ML` ضمن `RLS`.
3. **`users`** (`IMPLEMENTED` — 10 أعمدة: `id`, `tenant_id`, `email`, `hashed_password`, `full_name`, `phone`, `role`, `is_active`, `created_at`, `updated_at`) — مالك الكتابة: `IAM`؛ يُضاف عليه مشغل `trg_users_role_permission_guard` لمنع تحويل مستخدم يمتلك صفوفاً في `user_permissions` إلى `BRANCH_SUPERVISOR` أو تغيير `tenant_id` الخاص به.
4. **`user_branch_assignments`** (`IMPLEMENTED` — 5 أعمدة: `id`, `tenant_id`, `user_id`, `branch_id`, `assigned_at`) — مالك الكتابة: `IAM`؛ محمي بـ `fk_user_branch_user` و`fk_user_branch_branch`.
5. **`delivery_partners`** (`IMPLEMENTED` — 7 أعمدة: `id`, `name`, `code`, `adapter_name`, `is_active`, `created_at`, `updated_at`) — مالك الكتابة: `IAM` (`PLATFORM_SUPER_ADMIN` فقط)؛ يُفعَّل عليه `ENABLE + FORCE RLS` مع سياسات قراءة صريحة لـ `ordura_app` و`ordura_worker_parse` و`ordura_worker_apply` و`ordura_definer_auth`.
6. **`security_audit_logs`** (`IMPLEMENTED` — 12 عموداً: `id`, `tenant_id`, `actor_type`, `actor_id`, `ip_address`, `user_agent`, `action`, `resource_type`, `resource_id`, `status`, `details`, `created_at`) — مالك الكتابة: `IAM & Auth` (`Append-Only INSERT`)؛ يُضاف عليه مشغل `BEFORE TRUNCATE`.
- **جدول `partner_api_credentials` (`IMPLEMENTED — DEPRECATED`):** يحتفظ بأعمدته الـ 11 القائمة دون حذف لحين التحقق الفعلي من البيانات وترحيلها وفق القسم `11`، وتُسحب عنه كافة الصلاحيات التشغيلية (`NONE` لكل أدوار التشغيل والـ `Definer`).

---

#### جدول 7: `permissions` (`PLANNED` — `APPROVED DECISION` للتطبيع)
- **مالك الكتابة الوحيد:** `IAM & Partner Mapping` (بذر مرجعي ثابت للرموز الثلاثة عبر دور `ordura_migrator` في مرحلة `Expand` قبل تفعيل `FORCE RLS` مباشرةً داخل نفس معاملة الترحيل).
- **عزل المؤسسة:** جدول كتالوج قدرات ثابت على مستوى المنصة (`System-scoped` — لا يحتوي بيانات مستأجرين)، خاضع لـ `ENABLE + FORCE RLS` بسياسة قراءة `SELECT` فقط لدور `ordura_app`، وبلا أي صلاحيات كتابة (`INSERT / UPDATE / DELETE = NONE`) لأي دور تشغيل.
- **مسؤولية القراءة والكتابة:** يُقرأ من `deps.py` و`ingestion_ops_service.py` للتحقق من الصلاحيات الثلاث المعتمدة فقط (`D5`, `D16`).

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY` |
| `code` | `VARCHAR(100)` | `NO` | — | `UNIQUE` + `ck_permissions_code_allowed` (القيم الثلاث فقط) |
| `description` | `TEXT` | `YES` | `NULL` | وصف الصلاحية النطاقية |
| `created_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت الإدراج |

---

#### جدول 8: `user_permissions` (`PLANNED` — `APPROVED DECISION` للتطبيع)
- **مالك الكتابة الوحيد:** `IAM & Partner Mapping`.
- **عزل المؤسسة وسلامة الهوية:** خاضع لـ `ENABLE + FORCE RLS`؛ يفرض المشغل `trg_user_permissions_guard` تطابق `tenant_id` مع `users.tenant_id` للمستخدم المستهدف (`NULL` لـ `PLATFORM_SUPER_ADMIN` و`UUID` لـ `RESTAURANT_ADMIN`), ويحظر منح أي صلاحية لـ `BRANCH_SUPERVISOR`، ويتحقق من هوية المانح `granted_by_user_id` (انظر القسم `6.2`).

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY` |
| `tenant_id` | `UUID` | `YES` | `NULL` | `FK -> tenants(id) ON DELETE RESTRICT`؛ يطابق `users.tenant_id` قسراً عبر `trg_user_permissions_guard` |
| `user_id` | `UUID` | `NO` | — | `FK -> users(id) ON DELETE CASCADE` + مركب `(tenant_id, user_id)`؛ `UNIQUE (user_id, permission_id)` |
| `permission_id` | `UUID` | `NO` | — | `FK -> permissions(id) ON DELETE RESTRICT` |
| `granted_by_user_id` | `UUID` | `YES` | `NULL` | `FK -> users(id) ON DELETE RESTRICT`؛ يُتحقق من دوره ومؤسسته عبر `trg_user_permissions_guard` |
| `granted_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت المنح |

---

#### جدول 9: `integrations` (`PLANNED` — القرار المعتمد `B-1`)
- **مالك الكتابة الوحيد:** `IAM & Partner Mapping` (`partner_mapping_service.py`) — مفصول كلياً عن `source_configs` (`F-01`).
- **عزل المؤسسة:** `tenant_id NOT NULL` خاضع لـ `ENABLE + FORCE RLS` ومقيد بمشغل `trg_integrations_immutable_cols_guard` الذي يمنع نقل التكامل بين المؤسسات أو المصادر؛ يسمح بتعدد التكاملات لنفس `(tenant_id, source_id)` عند الحاجة دون فرض `UNIQUE(tenant_id, source_id)`.
- **مسؤولية القراءة والكتابة:** يكتبه `IAM`؛ يقرؤه `ordura_definer_auth` في `Pre-Auth` (مقيداً ببادئة المفتاح والنشاط)، ويقرؤه `ordura_worker_apply` في `T2` ضمن `RLS` أحادي المؤسسة للتحقق من `AU-5`.

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY`؛ مع `uq_integrations_tenant_id` و`uq_integrations_tenant_source_id` |
| `tenant_id` | `UUID` | `NO` | — | `FK -> tenants(id) ON DELETE RESTRICT` |
| `source_id` | `UUID` | `NO` | — | `FK -> delivery_partners(id) ON DELETE RESTRICT` |
| `is_active` | `BOOLEAN` | `NO` | `true` | حالة فعالية التكامل لاستقبال الأحداث (`ADR-006 §3`, `v1.1 §3`) |
| `clock_skew_suspected` | `BOOLEAN` | `NO` | `false` | تنبيه انحراف ساعة المصدر (`v1.1 §10` — انظر القرار المفتوح `OD-06`) |
| `created_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت الإنشاء |
| `updated_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | آخر تعديل (`trg_touch_updated_at`) |

---

#### جدول 10: `integration_credentials` (`PLANNED` — القرار المعتمد `B-1`)
- **مالك الكتابة الوحيد:** `IAM & Partner Mapping` (`partner_mapping_service.py`).
- **عزل المؤسسة:** `tenant_id NOT NULL` مع مفتاح مركب `(tenant_id, integration_id) -> integrations(tenant_id, id)` وخاضع لـ `ENABLE + FORCE RLS`.
- **مسؤولية القراءة والكتابة:** يكتبه `IAM` (`ordura_app`: `INSERT` و`UPDATE` للأعمدة التشغيلية للإبطال/التدوير، و`SELECT` مقصور عمودياً على الأعمدة الإدارية غير السرية مع حجب `encrypted_signing_secret` و`encryption_nonce` عن `SELECT` المباشر لدور `ordura_app`)؛ ويقرأ النص المشفر والـ `Nonce` للتحقق **حصراً** الدور `ordura_definer_auth` في `Pre-Auth` مقيداً بـ `ordura.preauth_key_prefix`؛ **`NONE` لجميع أدوار العمال**.

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY` |
| `tenant_id` | `UUID` | `NO` | — | مالك التكامل |
| `integration_id` | `UUID` | `NO` | — | `Composite FK (tenant_id, integration_id) -> integrations(tenant_id, id) ON DELETE RESTRICT` |
| `key_prefix` | `VARCHAR(32)` | `NO` | — | `uq_integration_cred_prefix` + `ck_int_cred_prefix_nonempty` |
| `encrypted_signing_secret` | `BYTEA` | `NO` | — | مشفر بـ `AES-256-GCM` شاملاً `16-byte Tag`؛ `ck_int_cred_cipher_len (>= 32 bytes)` |
| `encryption_nonce` | `BYTEA` | `NO` | — | `Nonce` عشوائي؛ `ck_int_cred_nonce_len (= 12 bytes)` |
| `kek_version` | `INTEGER` | `NO` | — | إصدار `KEK` الخارجي؛ `ck_int_cred_kek_ver (>= 1)` |
| `is_active` | `BOOLEAN` | `NO` | `true` | يسمح بوجود اعتمادين نشطين مؤقتاً لنفس `integration_id` أثناء التدوير |
| `is_revoked` | `BOOLEAN` | `NO` | `false` | إبطال فوري للاعتماد |
| `revoked_at` | `TIMESTAMPTZ` | `YES` | `NULL` | `ck_int_cred_revocation`: إلزامي عند `is_revoked = true` |
| `expires_at` | `TIMESTAMPTZ` | `YES` | `NULL` | وقت انتهاء الصلاحية |
| `created_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت الإصدار |
| `rotated_at` | `TIMESTAMPTZ` | `YES` | `NULL` | وقت بدء التدوير |

---

#### جدول 11: `branch_partner_mappings` (`IMPLEMENTED` -> `PLANNED UPDATE` — البند ثالثاً)
- **مالك الكتابة الوحيد:** `IAM & Partner Mapping` (`partner_mapping_service.py`).
- **عزل المؤسسة:** `tenant_id NOT NULL` خاضع لـ `ENABLE + FORCE RLS` تحت `ordura.current_tenant_id` فقط.
- **مسؤولية القراءة والكتابة:** يكتبه `IAM`؛ يقرؤه `Branch Resolver` داخل `T2` (`ordura_worker_apply`) تحت سياق `job.tenant_id`.

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | الحالة والقيد الفيزيائي |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `IMPLEMENTED` — `PRIMARY KEY` |
| `tenant_id` | `UUID` | `NO` | — | `IMPLEMENTED` — `FK -> tenants(id) ON DELETE RESTRICT` |
| `branch_id` | `UUID` | `NO` | — | `IMPLEMENTED` — `Composite FK (tenant_id, branch_id) -> branches(tenant_id, id) ON DELETE RESTRICT` |
| `integration_id` | `UUID` | `NO` | — | **`PLANNED`** — `Composite FK (tenant_id, integration_id) -> integrations(tenant_id, id) ON DELETE RESTRICT` |
| `external_store_id` | `VARCHAR(150)` | `NO` | — | `IMPLEMENTED` — `uq_bpm_integration_store` + `ck_bpm_ext_store_nonempty` |
| `is_active` | `BOOLEAN` | `NO` | `true` | `IMPLEMENTED` — يُحذف الفهرس القديم `uq_branch_partner_active_tenant` لدعم تعدد الفروع |
| `created_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | `IMPLEMENTED` |
| `updated_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | `IMPLEMENTED` (`trg_touch_updated_at`) |

---

#### جدول 12: `menu_items` (`PLANNED` — القرار المعتمد `B-3`)
- **مالك الكتابة الوحيد:** `IAM & Partner Mapping`.
- **عزل المؤسسة:** `tenant_id NOT NULL` خاضع لـ `ENABLE + FORCE RLS`، مع `uq_menu_items_tenant_id (tenant_id, id)`.
- **مسؤولية القراءة والكتابة:** يدار من لوحة المطعم؛ **لا يقرؤه ولا يشترطه مسار استقبال `ORDER_UPSERT`**؛ وتبقى الأسعار والتوفر على مستوى الفروع ضمن `OD-01`.

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY`؛ مع `uq_menu_items_tenant_id` |
| `tenant_id` | `UUID` | `NO` | — | `FK -> tenants(id) ON DELETE RESTRICT` |
| `name` | `VARCHAR(255)` | `NO` | — | `ck_menu_items_name_nonempty` (`btrim(name) <> ''`) |
| `description` | `TEXT` | `YES` | `NULL` | وصف اختياري للصنف |
| `is_active` | `BOOLEAN` | `NO` | `true` | حالة نشاط الصنف في سجل المؤسسة |
| `created_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت الإنشاء |
| `updated_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | آخر تعديل (`trg_touch_updated_at`) |

---

### 5.2 نطاق `Ingestion & Durable Job Pipeline` (المالك الوحيد للكتابة: `Ingestion Module`)

#### جدول 13: `source_status_mapping_versions` (`PLANNED` — التطبيع المعتمد `ثانياً-1`)
- **مالك الكتابة الوحيد:** `Ingestion Module` (`ingestion_ops_service.py`) — `Append-Only` (`MP-4`).
- **عزل المؤسسة:** إعدادات منصة على مستوى المصدر (`ENABLE + FORCE RLS` لقراءة `ordura_app` و`ordura_worker_apply`).

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY` |
| `source_id` | `UUID` | `NO` | — | `FK -> delivery_partners(id) ON DELETE RESTRICT` |
| `mapping_version` | `INTEGER` | `NO` | — | `ck_ssm_versions_ver_pos (>= 1)`؛ `uq_ssm_versions_source_ver` |
| `published_by_user_id` | `UUID` | `YES` | `NULL` | `FK -> users(id) ON DELETE RESTRICT` |
| `notes` | `TEXT` | `YES` | `NULL` | سبب أو ملاحظة نشر الإصدار |
| `published_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت نشر الإصدار |

---

#### جدول 14: `source_status_mapping_entries` (`PLANNED` — التطبيع المعتمد `ثانياً-1`)
- **مالك الكتابة الوحيد:** `Ingestion Module` (`ingestion_ops_service.py`) — `Append-Only` (`MP-4`).
- **عزل المؤسسة:** إعدادات منصة تُقرأ مع `source_configs` في استعلام واحد داخل `T2` (`MP-3`).

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY` |
| `source_id` | `UUID` | `NO` | — | المصدر المالك للإصدار |
| `mapping_version` | `INTEGER` | `NO` | — | `ck_ssm_entries_ver_pos (>= 1)` + `Composite FK -> source_status_mapping_versions` |
| `source_status_raw` | `TEXT` | `NO` | — | `ck_ssm_entries_raw_nonempty` + `uq_ssm_entries_raw_status` |
| `canonical_status` | `VARCHAR(32)` | `NO` | — | `ck_ssm_entries_canonical_status` (الحالات السبع المعتمدة) |
| `created_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت الإدراج |

---

#### جدول 15: `source_configs` (`PLANNED` — التطبيع المعتمد `ثانياً-1` + `v1.1 §2, §7, §10, §12`)
- **مالك الكتابة الوحيد:** `Ingestion Module` (`ingestion_ops_service.py`) — مفصول كلياً عن `integrations` (`F-01`).

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY` |
| `source_id` | `UUID` | `NO` | — | `UNIQUE`، `FK -> delivery_partners(id) ON DELETE RESTRICT` |
| `active_mapping_version` | `INTEGER` | `YES` | `NULL` | `ck_source_configs_active_ver_pos` + `Composite FK (source_id, active_mapping_version) -> source_status_mapping_versions MATCH SIMPLE ON DELETE RESTRICT` |
| `freshness_mode` | `VARCHAR(20)` | `NO` | — | `ck_source_configs_freshness_mode` (`'VERSION'` أو `'UPDATED_AT'`) |
| `require_freshness_token` | `BOOLEAN` | `NO` | `false` | هل يشترط عقد المصدر وجود علامة حداثة (`v1.1 §7-4`) |
| `latest_snapshot_guaranteed` | `BOOLEAN` | `NO` | `false` | ضمان اللقطة الكاملة الأحدث عند التحديث (`v1.1 §2, §7`) |
| `declared_timezone` | `VARCHAR(64)` | `YES` | `NULL` | `ck_source_configs_tz_nonempty` |
| `max_future_skew_seconds` | `INTEGER` | `NO` | `300` | `ck_source_configs_skew_bounds (>= 0)` |
| `max_past_placed_skew_seconds` | `INTEGER` | `NO` | `300` | `ck_source_configs_skew_bounds (>= 0)` |
| `late_arrival_warn_seconds` | `INTEGER` | `NO` | `86400` | `ck_source_configs_skew_bounds (>= 0)` |
| `skew_monitor_window_size` | `INTEGER` | `NO` | `50` | `ck_source_configs_skew_bounds (>= 1)` |
| `skew_alert_upper_ms` | `BIGINT` | `NO` | `600000` | `ck_source_configs_skew_bounds (> 0)` |
| `skew_alert_lower_ms` | `BIGINT` | `NO` | `-300000` | `ck_source_configs_skew_bounds (< 0)` |
| `created_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت الإنشاء |
| `updated_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | آخر تعديل (`trg_touch_updated_at`) |

---

#### جدول 16: `raw_events` (`PLANNED` — `Ingestion Pipeline v0.3.1.1 §3, §4.3, §5.4, §13`)
- **مالك الكتابة الوحيد:** `Ingestion Module` (`intake_service`, `derive` تحت `L4`, `Purger`).
- **عزل المؤسسة:** `tenant_id NOT NULL` خاضع لـ `ENABLE + FORCE RLS` مع حجب عمودي صارم لـ `raw_payload` عن `ordura_worker_queue` و`ordura_worker_apply`.

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY` (`raw_event_id`)؛ مع `uq_raw_events_tenant_id` |
| `tenant_id` | `UUID` | `NO` | — | `FK -> tenants(id) ON DELETE RESTRICT` |
| `source_id` | `UUID` | `NO` | — | `FK -> delivery_partners(id) ON DELETE RESTRICT` |
| `integration_id` | `UUID` | `NO` | — | `Composite FK (tenant_id, source_id, integration_id) -> integrations` |
| `raw_payload` | `BYTEA` | `YES` | — | محروس بـ `trg_raw_events_payload_guard` و`ck_raw_events_purge_sync` (`IN-2`) |
| `payload_sha256` | `CHAR(64)` | `NO` | — | `ck_raw_events_payload_sha256_hex` (64 محرفاً ست عشرياً) |
| `payload_size_bytes` | `INTEGER` | `NO` | — | `ck_raw_events_size (0 .. 262144)` |
| `filtered_headers` | `JSONB` | `NO` | `'{}'::jsonb` | `ck_raw_events_headers_obj` (`jsonb_typeof = 'object'`) |
| `signature_fingerprint` | `CHAR(64)` | `NO` | — | `ck_raw_events_sig_fingerprint_hex` + `uq_raw_events_integration_sig` (`IDM-5`) |
| `adapter_version` | `VARCHAR(50)` | `YES` | `NULL` | إصدار المحول المسجل عند التحليل (`§7`) |
| `derived_state` | `VARCHAR(20)` | `NO` | — | `ck_raw_events_derived_state` (الحالات الخمس في `§4.3`) |
| `final_reason` | `VARCHAR(64)` | `YES` | `NULL` | `ck_raw_events_final_reason_coupling` (غير فارغ إذا وفقط إذا `derived_state = 'REJECTED'`) |
| `succeeded_jobs_count` | `INTEGER` | `NO` | `0` | `ck_raw_events_job_counts_nonneg (>= 0)` |
| `rejected_jobs_count` | `INTEGER` | `NO` | `0` | `ck_raw_events_job_counts_nonneg (>= 0)` |
| `cancelled_jobs_count` | `INTEGER` | `NO` | `0` | `ck_raw_events_job_counts_nonneg (>= 0)` |
| `received_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت الاستقبال الخادمي ومرجع الـ 90 يوماً |
| `payload_purged_at` | `TIMESTAMPTZ` | `YES` | `NULL` | `ck_raw_events_purge_sync` |
| `updated_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | آخر تسوية (`trg_touch_updated_at`) |

---

#### جدول 17: `processing_jobs` (`PLANNED` — **29 عموداً فيزيائياً** شاملةً جسم `CanonicalEvent` في `APPLY_EVENT`)
- **مالك الكتابة الوحيد:** `Ingestion Module`.
- **تقسيم الأعمدة الـ 29 وعزل المؤسسة وتضييق الصفوف والأعمدة:** `tenant_id NOT NULL` خاضع لـ `ENABLE + FORCE RLS`. تنقسم أعمدته الـ **29** بدقة دون تداخل إلى: **(1) `11` عموداً ثابتاً (`Immutable`)** (`id, tenant_id, source_id, integration_id, raw_event_id, job_type, event_ordinal, ordering_key, external_order_id, canonical_event, created_at`)، و**(2) `14` عموداً تشغيلياً لدورة الحياة والـ `Lease`** (`state, run_at, attempt_no, failed_attempts, release_count, released_at, expires_at, attempt_token, locked_by, lease_expires_at, last_outcome, reason_code, terminal_at, updated_at`)، و**(3) `4` أعمدة تتبع اختصاصية لكل مرحلة (`Traceability`)** (`adapter_version, mapping_version_used, order_id, replay_generation`). يُمنح كل دور قائمة أعمدة مخصصة `UPDATE (column_list)` (`§9.3.2`) مع سياسات `RLS` مقيدة بالحالات غير النهائية (`§9.4.1`) ومشغلي `trg_jobs_immutable_cols_guard` و`trg_jobs_state_transition_guard` اللذين يربطان كل انتقال بالعملية وملكية الـ `Lease`، وحجب قراءة `canonical_event` عن `ordura_worker_queue` (يرى `28` عموداً من أصل `29`).

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | التصنيف والقيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | **ثابت (`Immutable`)** — `PRIMARY KEY` (`job_id`)؛ مع `uq_processing_jobs_tenant_id` |
| `tenant_id` | `UUID` | `NO` | — | **ثابت (`Immutable`)** — المؤسسة المالكة (`trg_jobs_immutable_cols_guard`) |
| `source_id` | `UUID` | `NO` | — | **ثابت (`Immutable`)** — المصدر المالك (`trg_jobs_immutable_cols_guard`) |
| `integration_id` | `UUID` | `NO` | — | **ثابت (`Immutable`)** — `Composite FK (tenant_id, source_id, integration_id) -> integrations` |
| `raw_event_id` | `UUID` | `NO` | — | **ثابت (`Immutable`)** — `Composite FK (tenant_id, raw_event_id) -> raw_events` (`IN-1`) |
| `job_type` | `VARCHAR(20)` | `NO` | — | **ثابت (`Immutable`)** — `ck_jobs_job_type` (`'PARSE_RAW'`, `'APPLY_EVENT'`) |
| `event_ordinal` | `INTEGER` | `YES` | `NULL` | **ثابت (`Immutable`)** — `ck_jobs_event_ordinal_by_type` + `uq_jobs_apply_event_ordinal` (`IDM-4`) |
| `state` | `VARCHAR(24)` | `NO` | — | تشغيلي (`Operational`) — `ck_jobs_state` (الحالات السبع في `§4.1`) + `trg_jobs_state_transition_guard` (`LF-3`) |
| `run_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | تشغيلي (`queue`, `app`) — موعد الجاهزية للاستلام في `TC` |
| `attempt_no` | `INTEGER` | `NO` | `0` | تشغيلي (`queue` في `TC` فقط) — `ck_jobs_counters_bounds (>= 0)` |
| `failed_attempts` | `INTEGER` | `NO` | `0` | تشغيلي (`queue`, `app`) — `ck_jobs_counters_bounds (0 .. 5)` (`LK-7`) |
| `replay_generation` | `INTEGER` | `NO` | `0` | تتبع اختصاصي (`Traceability` — `app` في `TM replay` فقط) — `ck_jobs_counters_bounds (>= 0)` |
| `release_count` | `SMALLINT` | `NO` | `0` | تشغيلي (`queue` في `Releaser` فقط) — `ck_jobs_counters_bounds IN (0, 1)` (`IDM-8`, `WR-2`) |
| `released_at` | `TIMESTAMPTZ` | `YES` | `NULL` | تشغيلي (`queue` في `Releaser` فقط) — `ck_jobs_released_at_coupling` |
| `expires_at` | `TIMESTAMPTZ` | `YES` | `NULL` | تشغيلي (`apply`, `queue`) — `ck_jobs_waiting_fields` (`LF-4`) |
| `attempt_token` | `UUID` | `YES` | `NULL` | تشغيلي (`queue`, `parse`, `apply`) — `ck_jobs_running_lease_fields` |
| `locked_by` | `VARCHAR(128)` | `YES` | `NULL` | تشغيلي (`queue`, `parse`, `apply`) — `ck_jobs_running_lease_fields` |
| `lease_expires_at` | `TIMESTAMPTZ` | `YES` | `NULL` | تشغيلي (`queue`, `parse`, `apply`) — `ck_jobs_running_lease_fields` |
| `ordering_key` | `VARCHAR(300)` | `YES` | `NULL` | **ثابت (`Immutable`)** — `ck_jobs_apply_ordering_fields` (`NOT NULL` لكل `APPLY_EVENT`) |
| `external_order_id` | `VARCHAR(128)` | `YES` | `NULL` | **ثابت (`Immutable`)** — `ck_jobs_apply_ordering_fields` (لربط `Releaser` بواجهة الـ 4 أعمدة) |
| `canonical_event` | `JSONB` | `YES` | `NULL` | **ثابت (`Immutable`)** — `ck_jobs_canonical_event_presence` (`NOT NULL` كائن JSON طوال عمر `APPLY_EVENT` `RT-1`) |
| `adapter_version` | `VARCHAR(50)` | `YES` | `NULL` | تتبع اختصاصي (`Traceability` — `parse` فقط عند التسجيل الأول؛ يُمنع تغييره بعد ضبطه) |
| `mapping_version_used` | `INTEGER` | `YES` | `NULL` | تتبع اختصاصي (`Traceability` — `apply` في `T2` فقط) — `ck_jobs_mapping_ver_pos (>= 1)` (`MP-2`) |
| `last_outcome` | `VARCHAR(64)` | `YES` | `NULL` | تشغيلي (`queue`, `parse`, `apply`, `app`) — `ck_jobs_last_outcome_values` |
| `reason_code` | `VARCHAR(64)` | `YES` | `NULL` | تشغيلي (`queue`, `parse`, `apply`, `app`) — `ck_jobs_malformed_json_rejected` (`IN-3`) |
| `order_id` | `UUID` | `YES` | `NULL` | تتبع اختصاصي (`Traceability` — `apply` في `T2` فقط) — معرّف تتبع **بلا `FOREIGN KEY`** (`D17`) |
| `terminal_at` | `TIMESTAMPTZ` | `YES` | `NULL` | تشغيلي (`parse`, `apply`, `app`؛ غير قابل للتعديل من `queue`) — `ck_jobs_terminal_at_coupling` |
| `created_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | **ثابت (`Immutable`)** — وقت الإنشاء |
| `updated_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | تشغيلي — آخر تحديث (`trg_touch_updated_at`) |

---

#### جدول 18: `job_attempt_history` (`PLANNED` — **11 عموداً فيزيائياً** — `Ingestion Pipeline §3, §4.2, §6.1, §8`)
- **مالك الكتابة الوحيد:** `Ingestion Module`.
- **عزل المؤسسة وربط المحاولة بالمهمة الأب (`Parent-Linked Write-Once Completion`):** `tenant_id NOT NULL` خاضع لـ `ENABLE + FORCE RLS`؛ بلا حمولة خام وبلا أسرار. يُفصل بين العمليات الأربع صراحةً (`§9.3.2`): (1) **الإنشاء** مقصور على `ordura_worker_queue` في `TC` بحالة مفتوحة (`outcome IS NULL`) مع تحقق المشغل من مطابقة `(job_id, tenant_id, attempt_no, attempt_token, worker_id)` لصف المهمة الأب الجاري استلامها في `RUNNING` بعقد سارٍ، (2) **إغلاق المحاولة لمرة واحدة فقط** مشروطاً بـ `OLD.outcome IS NULL` وبالتحقق من ارتباط الرمز وصلاحية العقد للعامل أو ثبوت انتهاء العقد في `Reaper` (`LEASE_EXPIRED`) عبر `trg_job_attempts_write_once_guard`، (3) **القراءة** حسب نطاق كل دور، و(4) **حذف الاحتفاظ** مقصور على `Purger` بعد سنة ومقيد بـ `RLS` والمشغل `trg_job_attempts_purger_delete_guard`.

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | **ثابت (`Immutable`)** — `PRIMARY KEY` |
| `tenant_id` | `UUID` | `NO` | — | **ثابت (`Immutable`)** — المؤسسة المالكة |
| `job_id` | `UUID` | `NO` | — | **ثابت (`Immutable`)** — `Composite FK (tenant_id, job_id) -> processing_jobs(tenant_id, id) ON DELETE RESTRICT` |
| `attempt_no` | `INTEGER` | `NO` | — | **ثابت (`Immutable`)** — `ck_attempts_no_pos (>= 1)`؛ `UNIQUE (job_id, attempt_no)` |
| `attempt_token` | `UUID` | `NO` | — | **ثابت (`Immutable`)** — الرمز العشوائي للمحاولة |
| `worker_id` | `VARCHAR(128)` | `NO` | — | **ثابت (`Immutable`)** — `ck_attempts_worker_nonempty` |
| `started_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | **ثابت (`Immutable`)** — بداية الاستلام في `TC` |
| `finished_at` | `TIMESTAMPTZ` | `YES` | `NULL` | **يُكتب مرة واحدة عند الإغلاق (`Write-Once`)** — `ck_attempts_finish_coupling` |
| `outcome` | `VARCHAR(32)` | `YES` | `NULL` | **يُكتب مرة واحدة عند الإغلاق (`Write-Once`)** — `ck_attempts_outcome_values` + `uq_attempts_single_succeeded` (`IDM-6`) |
| `error_code` | `VARCHAR(64)` | `YES` | `NULL` | **يُكتب مرة واحدة عند الإغلاق (`Write-Once`)** — رمز الخطأ أو المراجعة |
| `mapping_version_used` | `INTEGER` | `YES` | `NULL` | **يُكتب مرة واحدة عند الإغلاق (`apply` فقط)** — `ck_attempts_mapping_ver_pos (>= 1)` (`D11`) |

---

#### جدول 19: `ingestion_audit_logs` (`PLANNED` — `Ingestion Pipeline D12, §12.3–12.4`)
- **مالك الكتابة الوحيد:** `Ingestion Module` (`ingestion_ops_service.py` داخل معاملة `TM` حصراً — `Append-Only`).
- **عزل المؤسسة وسلامة المنفّذ:** `tenant_id NOT NULL` خاضع لـ `ENABLE + FORCE RLS`؛ يفرض المشغل `trg_ingestion_audit_actor_guard` تطابق مؤسسة `actor_user_id` مع `tenant_id` لمسؤول المؤسسة أو كون المنفّذ `PLATFORM_SUPER_ADMIN` (`users.tenant_id IS NULL`) ويحظر `BRANCH_SUPERVISOR`.

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY` |
| `tenant_id` | `UUID` | `NO` | — | `FK -> tenants(id) ON DELETE RESTRICT` |
| `actor_user_id` | `UUID` | `NO` | — | `FK -> users(id) ON DELETE RESTRICT` + `trg_ingestion_audit_actor_guard` |
| `actor_role` | `VARCHAR(50)` | `NO` | — | `ck_ial_actor_role` (`'PLATFORM_SUPER_ADMIN'`, `'RESTAURANT_ADMIN'`) |
| `action` | `VARCHAR(32)` | `NO` | — | `ck_ial_action` (`'REPLAY'`, `'RESOLVE_REVIEW'`) |
| `job_id` | `UUID` | `NO` | — | معرّف المهمة المستهدفة (**بدون `FK`** — `§12.4`) |
| `raw_event_id` | `UUID` | `NO` | — | معرّف الحدث الخام الأب (**بدون `FK`** — `§12.4`) |
| `job_type` | `VARCHAR(20)` | `NO` | — | `ck_ial_job_type_by_action` |
| `replay_generation_after` | `INTEGER` | `YES` | `NULL` | `ck_ial_job_type_by_action` (إلزامي `>= 1` عند `REPLAY`) |
| `state_before` | `VARCHAR(24)` | `NO` | — | `ck_ial_states_by_action` (`'REJECTED'`, `'NEEDS_REVIEW'`) |
| `state_after` | `VARCHAR(24)` | `NO` | — | `ck_ial_states_by_action` (`'QUEUED'` أو `'CANCELLED'`) |
| `prior_review_reason` | `VARCHAR(64)` | `YES` | `NULL` | سبب المراجعة وقت الإجراء |
| `actor_reason` | `TEXT` | `NO` | — | `ck_ial_actor_reason_nonempty` (`btrim(actor_reason) <> ''`) |
| `created_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت التنفيذ بساعة قاعدة البيانات |

---

### 5.3 نطاق `Order Core & State Engine` (المالك الوحيد للكتابة: `Order Core`)

#### جدول 20: `orders` (`PLANNED` — `Canonical Order Model v1.1 §3` + `v1.2` + القرار `B-2`)
- **مالك الكتابة الوحيد:** `Order Core & State Engine` (عبر بوابة التنفيذ الضيقة `ordura_definer_order_core` داخل `T2`، أو مسار تحديث الموظف).
- **عزل المؤسسة:** `tenant_id NOT NULL` خاضع لـ `ENABLE + FORCE RLS`، مع حجب القراءة التجارية المباشرة عن جميع أدوار الـ `Worker` (`T45`). يخلو من `customer_rating` و`customer_review` التزاماً بقرار `B-2`.

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف (`v1.1 §3` + `IDM-1` + `IDM-7`) |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY`؛ مع `uq_orders_tenant_id` |
| `tenant_id` | `UUID` | `NO` | — | **ثابت (`trg_orders_immutable_cols_guard`)**؛ `FK -> tenants(id) ON DELETE RESTRICT` |
| `branch_id` | `UUID` | `NO` | — | **ثابت**؛ `Composite FK (tenant_id, branch_id) -> branches` |
| `source_id` | `UUID` | `NO` | — | **ثابت**؛ `FK -> delivery_partners(id) ON DELETE RESTRICT` |
| `integration_id` | `UUID` | `NO` | — | **ثابت**؛ `Composite FK (tenant_id, source_id, integration_id) -> integrations` |
| `external_order_id` | `VARCHAR(128)` | `NO` | — | **ثابت**؛ `ck_orders_ext_id_nonempty` + `uq_orders_canonical_key` (`IDM-1`) |
| `placed_at` | `TIMESTAMPTZ` | `NO` | — | **ثابت**؛ وقت إنشاء الطلب لدى المصدر |
| `source_version` | `BIGINT` | `YES` | `NULL` | `ck_orders_source_version_pos (>= 1)` + `ck_orders_freshness_exclusive` |
| `source_updated_at` | `TIMESTAMPTZ` | `YES` | `NULL` | `ck_orders_freshness_exclusive` (`num_nonnulls <= 1`) |
| `received_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت أول استقبال للطلب |
| `updated_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | آخر تعديل (`trg_touch_updated_at`) |
| `status` | `VARCHAR(32)` | `NO` | — | `ck_orders_status_values` (الحالات السبع في `v1.1 §6`) |
| `source_status_raw` | `TEXT` | `YES` | `NULL` | آخر حالة أصلية مقبولة من المصدر |
| `status_event_time` | `TIMESTAMPTZ` | `NO` | — | `event_time` للحدث الذي حدد الحالة الحالية |
| `status_received_at` | `TIMESTAMPTZ` | `NO` | — | وقت استقبال الحدث الذي حدد الحالة الحالية |
| `status_origin` | `VARCHAR(16)` | `NO` | — | `ck_orders_status_origin_values` (`'SOURCE'`, `'STAFF'`) |
| `status_conflict` | `BOOLEAN` | `NO` | `false` | يصبح `true` عند `CROSS_ORIGIN_FINAL_CONFLICT` (`v1.1 §11`) |
| `currency` | `CHAR(3)` | `NO` | — | **ثابت**؛ `ck_orders_currency_iso` (`` `^[A-Z]{3}$` ``) |
| `total_amount` | `NUMERIC(14, 3)` | `NO` | — | `ck_orders_amounts_nonneg (>= 0)` |
| `subtotal_amount` | `NUMERIC(14, 3)` | `YES` | `NULL` | `ck_orders_amounts_nonneg (>= 0)` |
| `discount_total` | `NUMERIC(14, 3)` | `YES` | `NULL` | `ck_orders_amounts_nonneg (>= 0)` |
| `delivery_fee` | `NUMERIC(14, 3)` | `YES` | `NULL` | `ck_orders_amounts_nonneg (>= 0)` |
| `tax_total` | `NUMERIC(14, 3)` | `YES` | `NULL` | `ck_orders_amounts_nonneg (>= 0)` |
| `cancelled_at` | `TIMESTAMPTZ` | `YES` | `NULL` | وقت الإلغاء إن وفره المصدر |
| `cancel_reason_raw` | `TEXT` | `YES` | `NULL` | سبب الإلغاء النصي كما ورد |
| `content_hash` | `CHAR(64)` | `NO` | — | `ck_orders_content_hash_hex` (64 محرفاً ست عشرياً) |
| `content_hash_version` | `SMALLINT` | `NO` | `1` | `ck_orders_hash_version_pos (>= 1)` |
| `has_quality_warning` | `BOOLEAN` | `NO` | `false` | تحذير عدم تطابق حسابي أو تخطي حالات |
| `source_extras` | `JSONB` | `YES` | `NULL` | `ck_orders_extras_obj_size` (كائن JSON حتى `16384` بايت) |

---

#### جدول 21: `order_items` (`PLANNED` — `Canonical Order Model v1.1 §4` + القرار `B-3`)
- **مالك الكتابة الوحيد:** `Order Core & State Engine`.
- **عزل المؤسسة:** `tenant_id NOT NULL` خاضع لـ `ENABLE + FORCE RLS` ومقيد بمفتاح مركب إلى `orders` ومفتاح مركب اختياري إلى `menu_items`، ومحجوب عن العمال (`T45`).

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY` |
| `tenant_id` | `UUID` | `NO` | — | المؤسسة المالكة |
| `order_id` | `UUID` | `NO` | — | `Composite FK (tenant_id, order_id) -> orders(tenant_id, id) ON DELETE RESTRICT` |
| `line_no` | `INTEGER` | `NO` | — | `ck_order_items_line_no_pos (>= 1)` + `uq_order_items_order_line` (`IDM-3`) |
| `external_item_id` | `VARCHAR(128)` | `YES` | `NULL` | `ck_order_items_ext_id_nonempty` |
| `item_name` | `VARCHAR(255)` | `NO` | — | `ck_order_items_name_nonempty` |
| `item_description` | `TEXT` | `YES` | `NULL` | وصف الصنف وقت الطلب |
| `unit_price` | `NUMERIC(14, 3)` | `NO` | — | `ck_order_items_prices_nonneg (>= 0)` |
| `quantity` | `INTEGER` | `NO` | — | `ck_order_items_quantity_pos (> 0)` |
| `line_total` | `NUMERIC(14, 3)` | `NO` | — | `ck_order_items_prices_nonneg (>= 0)` |
| `options` | `JSONB` | `YES` | `NULL` | `ck_order_items_options_array` (`jsonb_typeof = 'array'`) |
| `menu_item_id` | `UUID` | `YES` | `NULL` | اختياري (`B-3`)؛ `Composite FK (tenant_id, menu_item_id) -> menu_items MATCH SIMPLE ON DELETE RESTRICT` |

---

#### جدول 22: `order_status_history` (`PLANNED` — `v1.1 §5` + تعديلات `v1.2` في `Pipeline §16.1`)
- **مالك الكتابة الوحيد:** `Order Core & State Engine` (`Append-Only INSERT`).
- **عزل المؤسسة وسلامة المنفّذ:** `tenant_id NOT NULL` خاضع لـ `ENABLE + FORCE RLS` ومحجوب عن العمال (`T45`)؛ يتحقق المشغل `trg_osh_actor_tenant_guard` عند `origin = 'STAFF'` من انتماء `actor_user_id` لنفس المؤسسة `NEW.tenant_id` (انظر القسم `6.2`).

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY` |
| `tenant_id` | `UUID` | `NO` | — | المؤسسة المالكة |
| `order_id` | `UUID` | `NO` | — | `Composite FK (tenant_id, order_id) -> orders(tenant_id, id) ON DELETE RESTRICT` |
| `origin` | `VARCHAR(16)` | `NO` | — | `ck_osh_origin_values` (`'SOURCE'`, `'STAFF'`) |
| `actor_user_id` | `UUID` | `YES` | `NULL` | `FK -> users(id) ON DELETE RESTRICT` + `ck_osh_actor_origin` + `trg_osh_actor_tenant_guard` |
| `status` | `VARCHAR(32)` | `NO` | — | `ck_osh_status_values` (الحالات السبع) |
| `previous_status` | `VARCHAR(32)` | `YES` | `NULL` | `ck_osh_prev_status_values` |
| `source_status_raw` | `TEXT` | `YES` | `NULL` | `ck_osh_source_raw_mapping` (إلزامي غير فارغ عند `origin = 'SOURCE'`) |
| `mapping_version` | `INTEGER` | `YES` | `NULL` | `ck_osh_source_raw_mapping` (`>= 1` عند `origin = 'SOURCE'` — `v1.2 D11`) |
| `external_event_id` | `TEXT` | `YES` | `NULL` | `ck_osh_ext_event_id_coupling` |
| `dedup_key` | `TEXT` | `NO` | — | `ck_osh_dedup_key_nonempty` + `uq_osh_tenant_order_dedup` (`IDM-2`) |
| `dedup_key_type` | `VARCHAR(32)` | `NO` | — | `ck_osh_dedup_key_type` (`'EXTERNAL_EVENT_ID'`, `'FALLBACK_FINGERPRINT'`) |
| `event_time` | `TIMESTAMPTZ` | `NO` | — | وقت وقوع الحدث لدى مصدره |
| `received_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت استقبال ORDURA |
| `clock_skew_ms` | `BIGINT` | `NO` | — | `received_at - event_time` بالملي ثانية |
| `applied` | `BOOLEAN` | `NO` | — | `ck_osh_applied_outcome_coupling` |
| `transition_kind` | `VARCHAR(24)` | `YES` | `NULL` | `ck_osh_transition_kind_values` + `ck_osh_applied_outcome_coupling` |
| `ignored_reason` | `VARCHAR(40)` | `YES` | `NULL` | `ck_osh_ignored_reason_values` + `ck_osh_applied_outcome_coupling` |
| `raw_event_id` | `UUID` | `YES` | `NULL` | **مرجع تتبع بلا `FOREIGN KEY` (`D17`, `v1.2 §16.1`)** |
| `job_id` | `UUID` | `YES` | `NULL` | **مرجع تتبع بلا `FOREIGN KEY` (`D17`, `v1.2 §16.1`)** |

---

#### جدول 23: `order_content_revisions` (`PLANNED` — التطبيع المعتمد `ثانياً-2` + `D7`, `§13.4`, `I10`)
- **مالك الكتابة الوحيد:** `Order Core & State Engine` (`Append-Only` يُدرج داخل `T2` تحت قفل `orders` `FOR UPDATE` قبل الاستبدال، ويبقى دائماً مع الطلب `RT-3`).
- **عزل المؤسسة وضمان التتابع `I10`:** `tenant_id NOT NULL` خاضع لـ `ENABLE + FORCE RLS` ومحجوب عن العمال (`T45`)؛ التتابع الخالي من الفجوات لـ `revision_no` مفروض عبر قفل `L2` وبوابة التحديث ومشغل `trg_ocr_enforce_gapless_sequence` (انظر القسم `7.5`).

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY`؛ مع `uq_ocr_tenant_id` |
| `tenant_id` | `UUID` | `NO` | — | المؤسسة المالكة |
| `order_id` | `UUID` | `NO` | — | `Composite FK (tenant_id, order_id) -> orders(tenant_id, id) ON DELETE RESTRICT` |
| `revision_no` | `INTEGER` | `NO` | — | `ck_ocr_revision_no_pos (>= 1)` + `uq_ocr_order_revision_no` + **`trg_ocr_enforce_gapless_sequence` (`I10`)** |
| `currency` | `CHAR(3)` | `NO` | — | `ck_ocr_currency_iso` (`` `^[A-Z]{3}$` ``) |
| `total_amount` | `NUMERIC(14, 3)` | `NO` | — | `ck_ocr_amounts_nonneg (>= 0)` |
| `subtotal_amount` | `NUMERIC(14, 3)` | `YES` | `NULL` | `ck_ocr_amounts_nonneg (>= 0)` |
| `discount_total` | `NUMERIC(14, 3)` | `YES` | `NULL` | `ck_ocr_amounts_nonneg (>= 0)` |
| `delivery_fee` | `NUMERIC(14, 3)` | `YES` | `NULL` | `ck_ocr_amounts_nonneg (>= 0)` |
| `tax_total` | `NUMERIC(14, 3)` | `YES` | `NULL` | `ck_ocr_amounts_nonneg (>= 0)` |
| `content_hash` | `CHAR(64)` | `NO` | — | `ck_ocr_content_hash_hex` (64 محرفاً ست عشرياً) |
| `content_hash_version` | `SMALLINT` | `NO` | — | `ck_ocr_hash_version_pos (>= 1)` |
| `source_version` | `BIGINT` | `YES` | `NULL` | `ck_ocr_source_version_pos (>= 1)` + **`ck_ocr_freshness_exclusive`** |
| `source_updated_at` | `TIMESTAMPTZ` | `YES` | `NULL` | **`ck_ocr_freshness_exclusive`** (`num_nonnulls(source_version, source_updated_at) <= 1`) |
| `raw_event_id` | `UUID` | `YES` | `NULL` | الحدث المسبب للاستبدال (**بلا `FK` — `D17`**) |
| `job_id` | `UUID` | `YES` | `NULL` | المهمة المسببة للاستبدال (**بلا `FK` — `D17`**) |
| `replaced_at` | `TIMESTAMPTZ` | `NO` | `clock_timestamp()` | وقت استبدال النسخة |

---

#### جدول 24: `order_content_revision_items` (`PLANNED` — التطبيع المعتمد `ثانياً-2`)
- **مالك الكتابة الوحيد:** `Order Core & State Engine` (`Append-Only` علائقي).
- **عزل المؤسسة:** `tenant_id NOT NULL` خاضع لـ `ENABLE + FORCE RLS` ومقيد مركباً برأس النسخة `(tenant_id, revision_id)`.

| العمود | النوع الفيزيائي | Null | القيمة الافتراضية | القيد الفيزيائي والوصف |
| :--- | :--- | :---: | :--- | :--- |
| `id` | `UUID` | `NO` | `gen_random_uuid()` | `PRIMARY KEY` |
| `tenant_id` | `UUID` | `NO` | — | المؤسسة المالكة |
| `revision_id` | `UUID` | `NO` | — | `Composite FK (tenant_id, revision_id) -> order_content_revisions(tenant_id, id) ON DELETE RESTRICT` |
| `line_no` | `INTEGER` | `NO` | — | `ck_ocri_line_no_pos (>= 1)` + `uq_ocri_revision_line` |
| `external_item_id` | `VARCHAR(128)` | `YES` | `NULL` | `ck_ocri_ext_id_nonempty` |
| `item_name` | `VARCHAR(255)` | `NO` | — | `ck_ocri_name_nonempty` |
| `item_description` | `TEXT` | `YES` | `NULL` | وصف الصنف السابق |
| `unit_price` | `NUMERIC(14, 3)` | `NO` | — | `ck_ocri_prices_nonneg (>= 0)` |
| `quantity` | `INTEGER` | `NO` | — | `ck_ocri_quantity_pos (> 0)` |
| `line_total` | `NUMERIC(14, 3)` | `NO` | — | `ck_ocri_prices_nonneg (>= 0)` |
| `options` | `JSONB` | `YES` | `NULL` | `ck_ocri_options_array` (`jsonb_typeof = 'array'`) |
| `menu_item_id` | `UUID` | `YES` | `NULL` | معرّف الربط الاختياري وقت الاستبدال (بلا `FK` إلزامي) |

---

## 6. Primary Keys, Foreign Keys & Composite Keys

### 6.1 قاعدة المفاتيح المركبة العابرة للجداول (`Tenant-Safe Composite Foreign Keys`)
يحمل كل جدول أب متعدد المستأجرين قيد تفرد مركباً `UNIQUE (tenant_id, id)` لمنع أي ارتباط عابر للمؤسسات في محرك PostgreSQL:

| الجدول الأب | قيد التفرد المركب الخادم كهدف (`Target Unique Key`) | الجداول الأبناء المرتبطة به عبر `Composite Foreign Key` |
| :--- | :--- | :--- |
| `branches` | `uq_branches_tenant_id (tenant_id, id)` (`IMPLEMENTED`) | `user_branch_assignments` (`CASCADE`)، `branch_partner_mappings` (`RESTRICT`)، `orders` (`RESTRICT`) |
| `users` | `uq_users_tenant_id (tenant_id, id)` (`IMPLEMENTED`) | `user_branch_assignments` (`CASCADE`)، `user_permissions` (`CASCADE` + حراس `trg_user_permissions_guard` و`trg_users_role_permission_guard`) |
| `integrations` | `uq_integrations_tenant_id (tenant_id, id)` + `uq_integrations_tenant_source_id (tenant_id, source_id, id)` (`PLANNED`) | `integration_credentials` (`RESTRICT`)، `branch_partner_mappings` (`RESTRICT`)، `raw_events` (`RESTRICT`)، `processing_jobs` (`RESTRICT`)، `orders` (`RESTRICT`) |
| `menu_items` | `uq_menu_items_tenant_id (tenant_id, id)` (`PLANNED`) | `order_items` (`MATCH SIMPLE ON DELETE RESTRICT` — اختياري عند توفر `menu_item_id`) |
| `source_status_mapping_versions` | `uq_ssm_versions_source_ver (source_id, mapping_version)` (`PLANNED`) | `source_status_mapping_entries` (`RESTRICT`)، `source_configs` (`MATCH SIMPLE ON DELETE RESTRICT`) |
| `raw_events` | `uq_raw_events_tenant_id (tenant_id, id)` (`PLANNED`) | `processing_jobs` (`RESTRICT`) |
| `processing_jobs` | `uq_processing_jobs_tenant_id (tenant_id, id)` (`PLANNED`) | `job_attempt_history` (`RESTRICT`) |
| `orders` | `uq_orders_tenant_id (tenant_id, id)` (`PLANNED`) | `order_items` (`RESTRICT`)، `order_status_history` (`RESTRICT`)، `order_content_revisions` (`RESTRICT`) |
| `order_content_revisions` | `uq_ocr_tenant_id (tenant_id, id)` (`PLANNED`) | `order_content_revision_items` (`RESTRICT`) |

### 6.2 سلامة المؤسسة وهوية المستخدم ومعالجة `PLATFORM_SUPER_ADMIN` (`Tenant & Actor Identity Guards`)
لا يكفي المفتاح الخارجي البسيط `REFERENCES users(id)` لحماية أعمدة الفاعلين (`actor_user_id`, `user_id`, `granted_by_user_id`) من التسرب العابر للمؤسسات، كما أن المفتاح المركب `(tenant_id, actor_user_id)` وحده يعجز عن استيعاب `PLATFORM_SUPER_ADMIN` الذي يحمل `users.tenant_id IS NULL`. لذلك يفرض المخطط الضوابط الفيزيائية الأربعة التالية عبر مشغلات قاعدة بيانات محصنة (`SET search_path = pg_catalog, public, pg_temp`):

1. **التحقق من `actor_user_id` في `ingestion_audit_logs` (`trg_ingestion_audit_actor_guard` — `BEFORE INSERT`):**
   - وفق `Ingestion Pipeline D5, §12.2`، يُسمح بتنفيذ `REPLAY` و`RESOLVE_REVIEW` لفئتين فقط عند امتلاك الصلاحية الصريحة:
     - **`PLATFORM_SUPER_ADMIN`:** يشترط `u.role = 'PLATFORM_SUPER_ADMIN' AND u.tenant_id IS NULL AND NEW.actor_role = 'PLATFORM_SUPER_ADMIN'` (مسموح له عبر أي مؤسسة مستهدفة `NEW.tenant_id`).
     - **`RESTAURANT_ADMIN`:** يشترط **`u.role = 'RESTAURANT_ADMIN' AND u.tenant_id = NEW.tenant_id AND NEW.actor_role = 'RESTAURANT_ADMIN'`** (محصور قطعياً بمؤسسته).
     - يُرفض فوراً أي مستخدم بدور `BRANCH_SUPERVISOR` أو أي `RESTAURANT_ADMIN` تنتمي `u.tenant_id` الخاصة به لمؤسسة مغايرة لـ `NEW.tenant_id`.
2. **التحقق من `actor_user_id` في `order_status_history` (`trg_osh_actor_tenant_guard` — `BEFORE INSERT`):**
   - عندما تكون `NEW.origin = 'SOURCE'` يفرض القيد `ck_osh_actor_origin` أن `actor_user_id IS NULL`.
   - عندما تكون `NEW.origin = 'STAFF'` (`actor_user_id IS NOT NULL`)، يتحقق المشغل من سجل المستخدم في `public.users`:
     - إذا كان المستخدم تابعاً لمؤسسة (`u.role IN ('RESTAURANT_ADMIN', 'BRANCH_SUPERVISOR')`)، **يجب حتمياً أن يتحقق `u.tenant_id = NEW.tenant_id`**؛ أي محاولة لتسجيل مستخدم من مؤسسة أخرى تفشل فوراً.
     - معالجة `PLATFORM_SUPER_ADMIN` (`u.tenant_id IS NULL`): بما أن `Canonical Order Model v1.1 §5` يعرّف `STAFF` بأنه **موظف المطعم** وأن المنصة لا تتدخل تشغيلياً في الطلبات (`AGENTS.md §5.A`، بينما إجراء حسم `status_conflict` مؤجل وفق `v1.1 §13` و`Pipeline A4`)، **يرفض المشغل تسجيل `PLATFORM_SUPER_ADMIN` كمنفّذ لحدث `origin = 'STAFF'`** لمنع انتحال هوية موظف المطعم أو الخلط بين الإدارة المركزية والتشغيل اليومي للمطعم.
3. **التحقق المزدوج من المستهدف والمانح في `user_permissions` (`trg_user_permissions_guard` — `BEFORE INSERT OR UPDATE`):**
   - **المستخدم المستهدف (`NEW.user_id`):** يشترط `target_u.tenant_id IS NOT DISTINCT FROM NEW.tenant_id` (مغلقاً ثغرة `MATCH SIMPLE` عند `NULL`) **و** `target_u.role IN ('PLATFORM_SUPER_ADMIN', 'RESTAURANT_ADMIN')` (منع بات لـ `BRANCH_SUPERVISOR`).
   - **المستخدم المانح (`NEW.granted_by_user_id` عند كونه غير `NULL`):**
     - عند منح صلاحية لـ `PLATFORM_SUPER_ADMIN` (`NEW.tenant_id IS NULL`): يجب أن يكون المانح `PLATFORM_SUPER_ADMIN` حصراً (`granter.role = 'PLATFORM_SUPER_ADMIN' AND granter.tenant_id IS NULL`).
     - عند منح صلاحية لـ `RESTAURANT_ADMIN` (`NEW.tenant_id IS NOT NULL`): يجب أن يكون المانح إما `PLATFORM_SUPER_ADMIN` (`granter.tenant_id IS NULL`) أو `RESTAURANT_ADMIN` **ينتمي لنفس المؤسسة تماماً (`granter.tenant_id = NEW.tenant_id`)**؛ ويُرفض قطعياً كون المانح `BRANCH_SUPERVISOR` أو مسؤول مؤسسة أخرى.
4. **حماية تعديل الدور أو المؤسسة في `users` بعد وجود صلاحيات أو إسنادات (`trg_users_role_permission_guard` — `BEFORE UPDATE OF role, tenant_id ON users`):**
   - **منع بقاء صلاحيات نطاقية مع `BRANCH_SUPERVISOR`:** إذا تغيّر `NEW.role` إلى `'BRANCH_SUPERVISOR'` وكان للمستخدم صف واحد أو أكثر في `public.user_permissions`، **يرفض المشغل التحديث فوراً باستثناء صريح** يوجب سحب صفوف `user_permissions` أولاً قبل خفض الدور (`Fail-Closed`).
   - **منع تغيير مؤسسة المستخدم:** يرفض المشغل أي تعديل يغيّر `OLD.tenant_id` إلى قيمة مختلفة (`OLD.tenant_id IS DISTINCT FROM NEW.tenant_id`) لضمان ثبات هوية الانتماء المؤسسي عبر جميع الجداول المرتبطة.

### 6.3 إصلاح تعارض `SQLAlchemy ORM Cascade` مع `ON DELETE RESTRICT`
تُزال خاصية `delete` و`delete-orphan` من جميع علاقات `SQLAlchemy` المقابلة لمفاتيح خارجية تحمل `ON DELETE RESTRICT` (`Tenant.branches`, `Tenant.users`, `Tenant.branch_partner_mappings`, `Branch.partner_mappings`, وعلاقات `integrations` و`orders`)، مع تفعيل `passive_deletes=True` ليفوض `SQLAlchemy` قرار المنع لمحرك PostgreSQL.

---

## 7. Unique, Check Constraints & Partial Indexes

### 7.1 مصفوفة قيود التفرد والفهارس الفريدة الجزئية (`Unique & Partial Unique Indexes`)

| الجدول | اسم القيد / الفهرس | التعبير والأعمدة والشرط الجزئي (`WHERE`) | الحالة | الضمان المعماري |
| :--- | :--- | :--- | :---: | :--- |
| `users` | `uq_users_lower_email` | `UNIQUE INDEX ON (lower(email))` | `IMPLEMENTED` | فرادة البريد الإلكتروني عالمياً |
| `permissions` | `uq_permissions_code` | `UNIQUE (code)` | `PLANNED` | فرادة رمز الصلاحية |
| `user_permissions` | `uq_user_permissions_grant` | `UNIQUE (user_id, permission_id)` | `PLANNED` | منع تكرار منح الصلاحية |
| `integration_credentials` | `uq_integration_cred_prefix` | `UNIQUE (key_prefix)` | `PLANNED` | تحديد فريد للاعتماد في `Pre-Auth` |
| `branch_partner_mappings` | `uq_bpm_integration_store` | `UNIQUE (integration_id, external_store_id)` | `PLANNED` | حظر تكرار أو إعادة استخدام المتجر داخل نطاق `Integration` حتى بعد `is_active = false` |
| `source_configs` | `uq_source_configs_source` | `UNIQUE (source_id)` | `PLANNED` | سجل إعداد واحد لكل مصدر |
| `source_status_mapping_versions` | `uq_ssm_versions_source_ver` | `UNIQUE (source_id, mapping_version)` | `PLANNED` | فرادة رقم الإصدار لكل مصدر |
| `source_status_mapping_entries` | `uq_ssm_entries_raw_status` | `UNIQUE (source_id, mapping_version, source_status_raw)` | `PLANNED` | حتمية تحويل كل حالة أصلية داخل الإصدار |
| `raw_events` | `uq_raw_events_integration_sig` | `UNIQUE (integration_id, signature_fingerprint)` | `PLANNED` | `IN-4` / `IDM-5`: منع تكرار الحدث الموقّع وإرجاع الإيصال الأصلي |
| `processing_jobs` | `uq_jobs_single_parse_raw` | **`UNIQUE INDEX ON (raw_event_id) WHERE job_type = 'PARSE_RAW'`** | `PLANNED` | `IDM-4`: مهمة `PARSE_RAW` واحدة فقط لكل حدث خام |
| `processing_jobs` | `uq_jobs_apply_event_ordinal` | **`UNIQUE INDEX ON (raw_event_id, event_ordinal) WHERE job_type = 'APPLY_EVENT'`** | `PLANNED` | `IDM-4`: منع تكرار مهام `APPLY_EVENT` عند إعادة `TP` |
| `job_attempt_history` | `uq_attempts_job_attempt_no` | `UNIQUE (job_id, attempt_no)` | `PLANNED` | فرادة رقم المحاولة لكل مهمة |
| `job_attempt_history` | `uq_attempts_single_succeeded` | **`UNIQUE INDEX ON (job_id) WHERE outcome = 'SUCCEEDED'`** | `PLANNED` | `IDM-6`: استحالة تسجيل نجاح المهمة مرتين |
| `orders` | `uq_orders_canonical_key` | `UNIQUE (tenant_id, source_id, integration_id, external_order_id)` | `PLANNED` | `IDM-1` / `v1.1 §2`: منع إنشاء الطلب مرتين |
| `order_items` | `uq_order_items_order_line` | `UNIQUE (order_id, line_no)` | `PLANNED` | `IDM-3` / `v1.1 §4` |
| `order_status_history` | `uq_osh_tenant_order_dedup` | `UNIQUE (tenant_id, order_id, dedup_key)` | `PLANNED` | `IDM-2` / `v1.1 §5`: منع تكرار سجل الحالة |
| `order_content_revisions` | `uq_ocr_order_revision_no` | `UNIQUE (order_id, revision_no)` | `PLANNED` | `IDM-3`: منع تكرار رقم النسخة *(لا يضمن وحده غياب الفجوات؛ انظر `§7.5` لفرض `I10`)* |
| `order_content_revision_items` | `uq_ocri_revision_line` | `UNIQUE (revision_id, line_no)` | `PLANNED` | فرادة أسطر النسخة السابقة |

### 7.2 مصفوفة فهارس الأداء لطابور المهام، الصيانة، والتحليلات المباشرة (`Performance Indexes`)
- **فهارس الطابور والصيانة (`processing_jobs` & `raw_events`):**
  - `idx_jobs_claim_ready`: `ON processing_jobs (run_at, id) WHERE state = 'QUEUED'` (`TC`).
  - `idx_jobs_reaper_expired`: `ON processing_jobs (lease_expires_at) WHERE state = 'RUNNING'` (`Reaper`, `I2`).
  - `idx_jobs_waiting_key`: `ON processing_jobs (tenant_id, source_id, integration_id, external_order_id, id) WHERE state = 'WAITING_FOR_ORDER' AND release_count = 0` (`Releaser`, `I6`, `I7`).
  - `idx_jobs_sweeper_timeout`: `ON processing_jobs (expires_at) WHERE state = 'WAITING_FOR_ORDER'` (`Sweeper`, `WR-6`).
  - `idx_jobs_purger_retention`: `ON processing_jobs (raw_event_id, terminal_at) WHERE state IN ('SUCCEEDED', 'REJECTED', 'CANCELLED')` + `idx_raw_events_purge_90d`: `ON raw_events (received_at) WHERE raw_payload IS NOT NULL` (`Purger`).
- **فهارس التحليلات المباشرة وعرض الطلبات (`ADR-005`):**
  - `idx_orders_tenant_branch_placed`: `ON orders (tenant_id, branch_id, placed_at DESC)`.
  - `idx_orders_tenant_source_status`: `ON orders (tenant_id, source_id, status, placed_at DESC)`.
  - `idx_osh_order_event_time`: `ON order_status_history (tenant_id, order_id, event_time ASC) WHERE applied = true`.

### 7.3 السجل الكامل لقيود `CHECK` الفيزيائية المسماة (`Complete Named CHECK Constraints Inventory`)
لا يُترك أي نطاق قيم أو تنافٍ منطقي للوصف النصي في قاموس الأعمدة؛ تُفرض القيود الفيزيائية التالية في PostgreSQL:

| الجدول | اسم القيد (`CONSTRAINT`) | شرط `CHECK` الفيزيائي الدقيق في PostgreSQL | الحالة |
| :--- | :--- | :--- | :---: |
| `users` | `ck_users_role` | `role IN ('PLATFORM_SUPER_ADMIN', 'RESTAURANT_ADMIN', 'BRANCH_SUPERVISOR')` | `IMPLEMENTED` |
| `users` | `ck_users_tenant_role` | `((role = 'PLATFORM_SUPER_ADMIN' AND tenant_id IS NULL) OR (role <> 'PLATFORM_SUPER_ADMIN' AND tenant_id IS NOT NULL))` | `IMPLEMENTED` |
| `security_audit_logs` | `ck_audit_status` | `status IN ('SUCCESS', 'FAILURE', 'WARNING')` | `IMPLEMENTED` |
| `permissions` | `ck_permissions_code_allowed` | `code IN ('ingestion.replay', 'ingestion.resolve_review', 'ingestion.view_payload')` | `PLANNED` |
| `integration_credentials` | `ck_int_cred_prefix_nonempty` | `btrim(key_prefix) <> ''` | `PLANNED` |
| `integration_credentials` | `ck_int_cred_nonce_len` | `octet_length(encryption_nonce) = 12` | `PLANNED` |
| `integration_credentials` | `ck_int_cred_cipher_len` | `octet_length(encrypted_signing_secret) >= 32` | `PLANNED` |
| `integration_credentials` | `ck_int_cred_kek_ver` | `kek_version >= 1` | `PLANNED` |
| `integration_credentials` | `ck_int_cred_revocation` | `is_revoked = false OR revoked_at IS NOT NULL` | `PLANNED` |
| `branch_partner_mappings` | `ck_bpm_ext_store_nonempty` | `btrim(external_store_id) <> ''` | `PLANNED` |
| `menu_items` | `ck_menu_items_name_nonempty` | `btrim(name) <> ''` | `PLANNED` |
| `source_status_mapping_versions` | `ck_ssm_versions_ver_pos` | `mapping_version >= 1` | `PLANNED` |
| `source_status_mapping_entries` | `ck_ssm_entries_ver_pos` | `mapping_version >= 1` | `PLANNED` |
| `source_status_mapping_entries` | `ck_ssm_entries_raw_nonempty` | `btrim(source_status_raw) <> ''` | `PLANNED` |
| `source_status_mapping_entries` | `ck_ssm_entries_canonical_status` | `canonical_status IN ('NEW', 'PENDING_CONFIRMATION', 'PREPARING', 'READY', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')` | `PLANNED` |
| `source_configs` | `ck_source_configs_active_ver_pos` | `active_mapping_version IS NULL OR active_mapping_version >= 1` | `PLANNED` |
| `source_configs` | `ck_source_configs_freshness_mode` | `freshness_mode IN ('VERSION', 'UPDATED_AT')` | `PLANNED` |
| `source_configs` | `ck_source_configs_tz_nonempty` | `declared_timezone IS NULL OR btrim(declared_timezone) <> ''` | `PLANNED` |
| `source_configs` | `ck_source_configs_skew_bounds` | `max_future_skew_seconds >= 0 AND max_past_placed_skew_seconds >= 0 AND late_arrival_warn_seconds >= 0 AND skew_monitor_window_size >= 1 AND skew_alert_upper_ms > 0 AND skew_alert_lower_ms < 0` | `PLANNED` |
| `raw_events` | `ck_raw_events_size` | `payload_size_bytes >= 0 AND payload_size_bytes <= 262144` | `PLANNED` |
| `raw_events` | `ck_raw_events_payload_sha256_hex` | ``payload_sha256 ~ '^[0-9a-f]{64}$'`` | `PLANNED` |
| `raw_events` | `ck_raw_events_sig_fingerprint_hex` | ``signature_fingerprint ~ '^[0-9a-f]{64}$'`` | `PLANNED` |
| `raw_events` | `ck_raw_events_headers_obj` | `jsonb_typeof(filtered_headers) = 'object'` | `PLANNED` |
| `raw_events` | `ck_raw_events_derived_state` | `derived_state IN ('RECEIVED', 'PARSED', 'NEEDS_REVIEW', 'SETTLED', 'REJECTED')` | `PLANNED` |
| `raw_events` | `ck_raw_events_final_reason_coupling` | `(derived_state = 'REJECTED' AND final_reason IS NOT NULL AND btrim(final_reason) <> '') OR (derived_state <> 'REJECTED' AND final_reason IS NULL)` | `PLANNED` |
| `raw_events` | `ck_raw_events_job_counts_nonneg` | `succeeded_jobs_count >= 0 AND rejected_jobs_count >= 0 AND cancelled_jobs_count >= 0` | `PLANNED` |
| `raw_events` | `ck_raw_events_purge_sync` | `(raw_payload IS NULL) = (payload_purged_at IS NOT NULL)` | `PLANNED` |
| `processing_jobs` | `ck_jobs_job_type` | `job_type IN ('PARSE_RAW', 'APPLY_EVENT')` | `PLANNED` |
| `processing_jobs` | `ck_jobs_state` | `state IN ('QUEUED', 'RUNNING', 'WAITING_FOR_ORDER', 'SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'CANCELLED')` | `PLANNED` |
| `processing_jobs` | `ck_jobs_event_ordinal_by_type` | `(job_type = 'PARSE_RAW' AND event_ordinal IS NULL) OR (job_type = 'APPLY_EVENT' AND event_ordinal IS NOT NULL AND event_ordinal >= 0)` | `PLANNED` |
| `processing_jobs` | `ck_jobs_canonical_event_presence` | `(job_type = 'APPLY_EVENT' AND canonical_event IS NOT NULL AND jsonb_typeof(canonical_event) = 'object') OR (job_type = 'PARSE_RAW' AND canonical_event IS NULL)` | `PLANNED` |
| `processing_jobs` | `ck_jobs_counters_bounds` | `attempt_no >= 0 AND failed_attempts >= 0 AND failed_attempts <= 5 AND replay_generation >= 0 AND release_count IN (0, 1)` | `PLANNED` |
| `processing_jobs` | `ck_jobs_released_at_coupling` | `(release_count = 0 AND released_at IS NULL) OR (release_count = 1 AND released_at IS NOT NULL)` | `PLANNED` |
| `processing_jobs` | `ck_jobs_running_lease_fields` | `(state = 'RUNNING' AND attempt_token IS NOT NULL AND locked_by IS NOT NULL AND btrim(locked_by) <> '' AND lease_expires_at IS NOT NULL) OR (state <> 'RUNNING' AND attempt_token IS NULL AND locked_by IS NULL AND lease_expires_at IS NULL)` | `PLANNED` |
| `processing_jobs` | `ck_jobs_waiting_fields` | `(state = 'WAITING_FOR_ORDER' AND job_type = 'APPLY_EVENT' AND expires_at IS NOT NULL AND ordering_key IS NOT NULL) OR (state <> 'WAITING_FOR_ORDER' AND expires_at IS NULL)` | `PLANNED` |
| `processing_jobs` | `ck_jobs_apply_ordering_fields` | `(job_type = 'APPLY_EVENT' AND ordering_key IS NOT NULL AND btrim(ordering_key) <> '' AND external_order_id IS NOT NULL AND btrim(external_order_id) <> '') OR (job_type = 'PARSE_RAW' AND ordering_key IS NULL AND external_order_id IS NULL)` | `PLANNED` |
| `processing_jobs` | `ck_jobs_malformed_json_rejected` | `reason_code IS DISTINCT FROM 'MALFORMED_JSON' OR (job_type = 'PARSE_RAW' AND state = 'REJECTED')` | `PLANNED` |
| `processing_jobs` | `ck_jobs_last_outcome_values` | `last_outcome IS NULL OR last_outcome IN ('PARSE_SUCCEEDED', 'CREATED', 'UPDATED', 'DUPLICATE_IGNORED', 'STATUS_APPLIED', 'STATUS_RECORDED_ONLY', 'ORDER_NOT_FOUND', 'REJECTED_PARSE', 'REJECTED_INVALID', 'REJECTED_CONFLICT', 'NEEDS_REVIEW', 'TRANSIENT_ERROR', 'MANUALLY_CANCELLED')` | `PLANNED` |
| `processing_jobs` | `ck_jobs_terminal_at_coupling` | `(state IN ('SUCCEEDED', 'REJECTED', 'CANCELLED') AND terminal_at IS NOT NULL) OR (state NOT IN ('SUCCEEDED', 'REJECTED', 'CANCELLED') AND terminal_at IS NULL)` | `PLANNED` |
| `processing_jobs` | `ck_jobs_mapping_ver_pos` | `mapping_version_used IS NULL OR mapping_version_used >= 1` | `PLANNED` |
| `job_attempt_history` | `ck_attempts_no_pos` | `attempt_no >= 1` | `PLANNED` |
| `job_attempt_history` | `ck_attempts_worker_nonempty` | `btrim(worker_id) <> ''` | `PLANNED` |
| `job_attempt_history` | `ck_attempts_outcome_values` | `outcome IS NULL OR outcome IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'WAITING', 'TRANSIENT_ERROR', 'LEASE_EXPIRED', 'LEASE_LOST')` | `PLANNED` |
| `job_attempt_history` | `ck_attempts_finish_coupling` | `(outcome IS NULL AND finished_at IS NULL) OR (outcome IS NOT NULL AND finished_at IS NOT NULL AND finished_at >= started_at)` | `PLANNED` |
| `job_attempt_history` | `ck_attempts_mapping_ver_pos` | `mapping_version_used IS NULL OR mapping_version_used >= 1` | `PLANNED` |
| `ingestion_audit_logs` | `ck_ial_actor_role` | `actor_role IN ('PLATFORM_SUPER_ADMIN', 'RESTAURANT_ADMIN')` | `PLANNED` |
| `ingestion_audit_logs` | `ck_ial_action` | `action IN ('REPLAY', 'RESOLVE_REVIEW')` | `PLANNED` |
| `ingestion_audit_logs` | `ck_ial_job_type_by_action` | `(action = 'REPLAY' AND job_type = 'APPLY_EVENT' AND replay_generation_after IS NOT NULL AND replay_generation_after >= 1) OR (action = 'RESOLVE_REVIEW' AND job_type IN ('PARSE_RAW', 'APPLY_EVENT'))` | `PLANNED` |
| `ingestion_audit_logs` | `ck_ial_states_by_action` | `state_before IN ('REJECTED', 'NEEDS_REVIEW') AND ((action = 'REPLAY' AND state_after = 'QUEUED') OR (action = 'RESOLVE_REVIEW' AND state_after = 'CANCELLED'))` | `PLANNED` |
| `ingestion_audit_logs` | `ck_ial_actor_reason_nonempty` | `btrim(actor_reason) <> ''` | `PLANNED` |
| `orders` | `ck_orders_ext_id_nonempty` | `btrim(external_order_id) <> ''` | `PLANNED` |
| `orders` | `ck_orders_status_values` | `status IN ('NEW', 'PENDING_CONFIRMATION', 'PREPARING', 'READY', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')` | `PLANNED` |
| `orders` | `ck_orders_status_origin_values` | `status_origin IN ('SOURCE', 'STAFF')` | `PLANNED` |
| `orders` | `ck_orders_currency_iso` | ``currency ~ '^[A-Z]{3}$'`` | `PLANNED` |
| `orders` | `ck_orders_freshness_exclusive` | `num_nonnulls(source_version, source_updated_at) <= 1` | `PLANNED` |
| `orders` | `ck_orders_source_version_pos` | `source_version IS NULL OR source_version >= 1` | `PLANNED` |
| `orders` | `ck_orders_amounts_nonneg` | `total_amount >= 0 AND (subtotal_amount IS NULL OR subtotal_amount >= 0) AND (discount_total IS NULL OR discount_total >= 0) AND (delivery_fee IS NULL OR delivery_fee >= 0) AND (tax_total IS NULL OR tax_total >= 0)` | `PLANNED` |
| `orders` | `ck_orders_content_hash_hex` | ``content_hash ~ '^[0-9a-f]{64}$'`` | `PLANNED` |
| `orders` | `ck_orders_hash_version_pos` | `content_hash_version >= 1` | `PLANNED` |
| `orders` | `ck_orders_extras_obj_size` | `source_extras IS NULL OR (jsonb_typeof(source_extras) = 'object' AND octet_length(source_extras::text) <= 16384)` | `PLANNED` |
| `order_items` | `ck_order_items_line_no_pos` | `line_no >= 1` | `PLANNED` |
| `order_items` | `ck_order_items_name_nonempty` | `btrim(item_name) <> ''` | `PLANNED` |
| `order_items` | `ck_order_items_ext_id_nonempty` | `external_item_id IS NULL OR btrim(external_item_id) <> ''` | `PLANNED` |
| `order_items` | `ck_order_items_quantity_pos` | `quantity > 0` | `PLANNED` |
| `order_items` | `ck_order_items_prices_nonneg` | `unit_price >= 0 AND line_total >= 0` | `PLANNED` |
| `order_items` | `ck_order_items_options_array` | `options IS NULL OR jsonb_typeof(options) = 'array'` | `PLANNED` |
| `order_status_history` | `ck_osh_origin_values` | `origin IN ('SOURCE', 'STAFF')` | `PLANNED` |
| `order_status_history` | `ck_osh_actor_origin` | `(origin = 'STAFF') = (actor_user_id IS NOT NULL)` | `PLANNED` |
| `order_status_history` | `ck_osh_status_values` | `status IN ('NEW', 'PENDING_CONFIRMATION', 'PREPARING', 'READY', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')` | `PLANNED` |
| `order_status_history` | `ck_osh_prev_status_values` | `previous_status IS NULL OR previous_status IN ('NEW', 'PENDING_CONFIRMATION', 'PREPARING', 'READY', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')` | `PLANNED` |
| `order_status_history` | `ck_osh_source_raw_mapping` | `(origin = 'SOURCE' AND source_status_raw IS NOT NULL AND btrim(source_status_raw) <> '' AND mapping_version IS NOT NULL AND mapping_version >= 1) OR (origin = 'STAFF' AND source_status_raw IS NULL AND mapping_version IS NULL)` | `PLANNED` |
| `order_status_history` | `ck_osh_dedup_key_nonempty` | `btrim(dedup_key) <> ''` | `PLANNED` |
| `order_status_history` | `ck_osh_dedup_key_type` | `dedup_key_type IN ('EXTERNAL_EVENT_ID', 'FALLBACK_FINGERPRINT')` | `PLANNED` |
| `order_status_history` | `ck_osh_ext_event_id_coupling` | `(dedup_key_type = 'EXTERNAL_EVENT_ID' AND external_event_id IS NOT NULL AND btrim(external_event_id) <> '' AND dedup_key = external_event_id) OR (dedup_key_type = 'FALLBACK_FINGERPRINT' AND external_event_id IS NULL)` | `PLANNED` |
| `order_status_history` | `ck_osh_transition_kind_values` | `transition_kind IS NULL OR transition_kind IN ('NORMAL', 'SKIPPED_STATES')` | `PLANNED` |
| `order_status_history` | `ck_osh_ignored_reason_values` | `ignored_reason IS NULL OR ignored_reason IN ('TIME_ANOMALY', 'SAME_STATUS', 'ALREADY_FINAL', 'CROSS_ORIGIN_FINAL_CONFLICT', 'BACKWARD_TRANSITION', 'OUT_OF_ORDER_EVENT')` | `PLANNED` |
| `order_status_history` | `ck_osh_applied_outcome_coupling` | `(applied = true AND transition_kind IS NOT NULL AND ignored_reason IS NULL) OR (applied = false AND transition_kind IS NULL AND ignored_reason IS NOT NULL)` | `PLANNED` |
| `order_content_revisions` | `ck_ocr_revision_no_pos` | `revision_no >= 1` | `PLANNED` |
| `order_content_revisions` | `ck_ocr_currency_iso` | ``currency ~ '^[A-Z]{3}$'`` | `PLANNED` |
| `order_content_revisions` | `ck_ocr_amounts_nonneg` | `total_amount >= 0 AND (subtotal_amount IS NULL OR subtotal_amount >= 0) AND (discount_total IS NULL OR discount_total >= 0) AND (delivery_fee IS NULL OR delivery_fee >= 0) AND (tax_total IS NULL OR tax_total >= 0)` | `PLANNED` |
| `order_content_revisions` | `ck_ocr_content_hash_hex` | ``content_hash ~ '^[0-9a-f]{64}$'`` | `PLANNED` |
| `order_content_revisions` | `ck_ocr_hash_version_pos` | `content_hash_version >= 1` | `PLANNED` |
| `order_content_revisions` | `ck_ocr_freshness_exclusive` | `num_nonnulls(source_version, source_updated_at) <= 1` | `PLANNED` |
| `order_content_revisions` | `ck_ocr_source_version_pos` | `source_version IS NULL OR source_version >= 1` | `PLANNED` |
| `order_content_revision_items` | `ck_ocri_line_no_pos` | `line_no >= 1` | `PLANNED` |
| `order_content_revision_items` | `ck_ocri_name_nonempty` | `btrim(item_name) <> ''` | `PLANNED` |
| `order_content_revision_items` | `ck_ocri_ext_id_nonempty` | `external_item_id IS NULL OR btrim(external_item_id) <> ''` | `PLANNED` |
| `order_content_revision_items` | `ck_ocri_quantity_pos` | `quantity > 0` | `PLANNED` |
| `order_content_revision_items` | `ck_ocri_prices_nonneg` | `unit_price >= 0 AND line_total >= 0` | `PLANNED` |
| `order_content_revision_items` | `ck_ocri_options_array` | `options IS NULL OR jsonb_typeof(options) = 'array'` | `PLANNED` |

### 7.4 مشغلات قاعدة البيانات (`Database Triggers`)

| المشغل (`Trigger`) | الجدول المستهدف | التوقيت والحدث | الحالة | الوظيفة الحاكمة |
| :--- | :--- | :--- | :---: | :--- |
| `trg_security_audit_logs_immutable` | `security_audit_logs` | `BEFORE UPDATE OR DELETE FOR EACH ROW` | `IMPLEMENTED` | منع تعديل أو حذف سجلات التدقيق الأمني |
| `trg_prevent_immutable_truncate` | `security_audit_logs`, `ingestion_audit_logs`, `source_status_mapping_versions`, `source_status_mapping_entries`, `order_status_history`, `order_content_revisions`, `order_content_revision_items` | **`BEFORE TRUNCATE FOR EACH STATEMENT`** | `PROPOSED` | سد ثغرة تجاوز `TRUNCATE` لمشغلات الصفوف على الجداول التراكمية غير القابلة للحذف |
| `trg_append_only_immutable` | `ingestion_audit_logs`, `source_status_mapping_versions`, `source_status_mapping_entries`, `order_status_history`, `order_content_revisions`, `order_content_revision_items` | `BEFORE UPDATE OR DELETE FOR EACH ROW` | `PLANNED` | `AU-2`, `MP-4`, `IDM-2`, `RT-3`: منع أي تعديل أو حذف |
| `trg_ocr_enforce_gapless_sequence` | `order_content_revisions` | **`BEFORE INSERT FOR EACH ROW`** | `PLANNED` | **`I10`:** يقفل صف الطلب الأب `FOR UPDATE` (`L2`) ويرفض أي `NEW.revision_no` لا يساوي بالضبط `COALESCE(MAX(revision_no), 0) + 1` |
| `trg_raw_events_payload_guard` | `raw_events` | `BEFORE UPDATE FOR EACH ROW` | `PLANNED` | `IN-2`: منع تعديل البايتات والبصمات والترويسات وهوية المؤسسة/التكامل إلا تصفير `raw_payload` إلى `NULL` مرة واحدة فقط بعد استيفاء شروط الـ 90 يوماً (`RT-1`, `RT-5`) |
| `trg_raw_events_purger_delete_guard` | `raw_events` | `BEFORE DELETE FOR EACH ROW` | `PLANNED` | `RT-1`, `RT-4`, `RT-5`: رفض أي `DELETE` ما لم يمضِ عام كامل وعدم بقاء أي مهام تابعة للحدث الخام |
| `trg_jobs_immutable_cols_guard` | `processing_jobs` | `BEFORE UPDATE FOR EACH ROW` | `PLANNED` | رفض أي تغيير لأيٍّ من الأعمدة الـ 11 الثابتة (`id, tenant_id, source_id, integration_id, raw_event_id, job_type, event_ordinal, ordering_key, external_order_id, canonical_event, created_at`) أو تغيير `adapter_version` بعد تسجيله الأول |
| `trg_jobs_state_transition_guard` | `processing_jobs` | `BEFORE UPDATE FOR EACH ROW` | `PLANNED` | **`LF-3`, `LK-2`, `LK-4`:** فرض الانتقالات العشرة (`§4.2`) وربط كل انتقال بدور الاتصال وبشروط الـ `Lease`: التحقق من `OLD.lease_expires_at > clock_timestamp()` في `HB`/`TP`/`TPr`/`T2`، والتحقق من تطابق `OLD.attempt_token` مع `ordura.active_attempt_token` في `TF`/`TP`/`TPr`/`T2`، واشتراط `OLD.lease_expires_at < clock_timestamp()` في `Reaper` (`LEASE_EXPIRED`)، واشتراط ثبات كافة الأعمدة غير الداخلة في العملية المحددة |
| `trg_jobs_purger_delete_guard` | `processing_jobs` | `BEFORE DELETE FOR EACH ROW` | `PLANNED` | `RT-1`, `RT-4`, `RT-5`: رفض أي `DELETE` ما لم تكن جميع مهام الوحدة (`raw_event_id`) في `('SUCCEEDED', 'REJECTED', 'CANCELLED')` و`max(terminal_at) < clock_timestamp() - interval '1 year'` (حماية مطلقة لـ `NEEDS_REVIEW` والوحدات الحديثة) |
| `trg_jobs_manual_audit_deferred` | `processing_jobs` | **`AFTER UPDATE CONSTRAINT TRIGGER DEFERRABLE INITIALLY DEFERRED`** | `PROPOSED (Pending PoC)` | `AU-1`, `LF-3`: التحقق عند `COMMIT` من وجود سطر مطابق في `ingestion_audit_logs` داخل `TM` |
| `trg_job_attempts_write_once_guard` | `job_attempt_history` | `BEFORE INSERT OR UPDATE FOR EACH ROW` | `PLANNED` | **عند `INSERT` (`TC`):** التحقق من المهمة الأب `(job_id, tenant_id)` وأن `pj.state = 'RUNNING'` و`pj.attempt_no = NEW.attempt_no` و`pj.attempt_token = NEW.attempt_token` و`pj.locked_by = NEW.worker_id` و`pj.lease_expires_at > clock_timestamp()` مع `NEW.outcome IS NULL`. **عند `UPDATE`:** منع أي تعديل بعد الإغلاق (`OLD.outcome IS NOT NULL`) ومنع تغيير أعمدة الهوية الـ 7، والتمييز بين إغلاق العامل المالك للعقد (`OLD.attempt_token = ordura.active_attempt_token` المرتبط بـ `CAS` المهمة الأب) وإغلاق `Reaper` بـ `'LEASE_EXPIRED'` بعد ثبوت انتهاء `lease_expires_at` على نفس `attempt_no` |
| `trg_job_attempts_purger_delete_guard` | `job_attempt_history` | `BEFORE DELETE FOR EACH ROW` | `PLANNED` | `RT-1`, `RT-4`, `RT-5`: رفض أي `DELETE` من سجل المحاولات ما لم تكن وحدة المهمة الأب مستوفية بالكامل لشرط الحذف بعد سنة ولا تضم أي مهمة `NEEDS_REVIEW` أو غير منتهية |
| `trg_integrations_immutable_cols_guard` | `integrations` | `BEFORE UPDATE FOR EACH ROW` | `PLANNED` | منع تغيير `id` أو `tenant_id` أو `source_id` أو `created_at` لأي تكامل مسجل لمنع نقل التكامل بين المؤسسات أو المصادر |
| `trg_orders_immutable_cols_guard` | `orders` | `BEFORE UPDATE FOR EACH ROW` | `PLANNED` | `IDM-7` (`T35`): رفض تغيير الأعمدة السبعة الثابتة |
| `trg_user_permissions_guard` | `user_permissions` | `BEFORE INSERT OR UPDATE FOR EACH ROW` | `PLANNED` | فرض تطابق `tenant_id` مع المستخدم المستهدف، وحظر `BRANCH_SUPERVISOR`، والتحقق من صلاحية ومؤسسة `granted_by_user_id` |
| `trg_users_role_permission_guard` | `users` | **`BEFORE UPDATE OF role, tenant_id FOR EACH ROW`** | `PLANNED` | رفض تحويل المستخدم إلى `BRANCH_SUPERVISOR` عند وجود صفوف له في `user_permissions`، ورفض تغيير `tenant_id` |
| `trg_ingestion_audit_actor_guard` | `ingestion_audit_logs` | `BEFORE INSERT FOR EACH ROW` | `PLANNED` | التحقق من تطابق مؤسسة `actor_user_id` مع `NEW.tenant_id` لـ `RESTAURANT_ADMIN` أو كونه `PLATFORM_SUPER_ADMIN` |
| `trg_osh_actor_tenant_guard` | `order_status_history` | `BEFORE INSERT FOR EACH ROW` | `PLANNED` | التحقق عند `origin = 'STAFF'` من انتماء `actor_user_id` لنفس مؤسسة الطلب `NEW.tenant_id` |
| `trg_touch_updated_at` | الجداول القابلة للتحديث ذات عمود `updated_at` | `BEFORE UPDATE FOR EACH ROW` | `PROPOSED` | ضبط `NEW.updated_at := clock_timestamp()` تلقائياً بساعة قاعدة البيانات (`D15`) |

### 7.5 الضمان البنيوي لتتابع `revision_no` بلا فجوات (`Invariant I10 Enforcement`)
> [!IMPORTANT]
> **لماذا لا يكفي القيد `UNIQUE (order_id, revision_no)` ولا `PostgreSQL SEQUENCE` لتحقيق `I10`؟**  
> قيد `UNIQUE` يمنع التكرار فقط لكنه يقبل إدخال القفزة `(1 -> 5)`، بينما مولدات `SEQUENCE` تترك فجوات دائمة عند حدوث `ROLLBACK` لمعاملة `T2` (مثل فشل `CAS`).

يُفرض الثابت `I10` (`revision_no` متتابع `1, 2, 3, ...` بلا فجوات لكل طلب) عبر ثلاث طبقات متكاملة داخل معاملة `T2`:
1. **التسلسل الحتمي تحت قفلي `L1` و`L2` دون `SEQUENCE` خارجي:** في معاملة `T2`، يُؤخذ أولاً القفل الاستشاري `L1` على `ordering_key`، ثم تقفل دالة `fn_t2_get_order_control_envelope` صف الطلب في `public.orders` بـ `FOR UPDATE` (`L2`) وتقرأ العدد الحالي للنسخ `v_current_rev_count := COALESCE((SELECT MAX(revision_no) FROM public.order_content_revisions WHERE order_id = v_order_id), 0)`. إن حدث `ROLLBACK` لاحقاً في `T2`، يتراجع الإدراج بالكامل فلا تنشأ أي فجوة.
2. **منع تمرير رقم عشوائي عبر واجهة البيانات (`Data Interface Guard`):** لا تقبل دالة `fn_t2_archive_and_replace_order_content` معامل `revision_no` حرّاً من المستدعي؛ بل تستقبل `p_expected_revision_count INTEGER` (المقروء تحت `L1`/`L2` مع `p_expected_content_hash`)، وتعيد التحقق تحت قفل `orders FOR UPDATE` من أن `COALESCE(MAX(revision_no), 0) = p_expected_revision_count`، ثم تحسب هي داخلياً `v_next_revision_no := p_expected_revision_count + 1` وتدرجه. عند أي عدم تطابق متزامن تفشل الجملة الشرطية بصفر صفوف وتُعاد `T2` بأمان (`IDM-3`).
3. **حارس المشغل الفيزيائي ومنع الحذف (`trg_ocr_enforce_gapless_sequence` + `trg_append_only_immutable`):** قبل أي `INSERT` على `order_content_revisions`، يقفل المشغل صف الطلب الأب في `public.orders` بـ `FOR UPDATE` ويتحقق من `NEW.revision_no = COALESCE((SELECT MAX(revision_no) FROM public.order_content_revisions WHERE order_id = NEW.order_id), 0) + 1` ويرفع استثناءً فورياً عند أي مخالفة؛ بينما يمنع `trg_append_only_immutable` حذف أو تعديل أي نسخة سابقة من المنتصف.

---

## 8. Transaction & Data Ownership Mapping

### 8.1 مصفوفة ملكية الكتابة والقراءة الكاملة (`Single Write Owner Matrix`)

| الجدول | الحالة | المالك الوحيد للكتابة (`Single Write Owner`) | عمليات الكتابة المسموحة | من يقرأ الجدول (`Read Consumers`) |
| :--- | :---: | :--- | :--- | :--- |
| `tenants` | `IMPLEMENTED` | `IAM & Partner Mapping` | إنشاء/تحديث (`PLATFORM_SUPER_ADMIN`) | `IAM`, `Analytics` *(ضمن RLS)* |
| `branches` | `IMPLEMENTED` | `IAM & Partner Mapping` | إنشاء/تحديث فروع المؤسسة | `IAM`, `Branch Resolver` (`T2`), `Order Query`, `Analytics`, `ML` |
| `users` | `IMPLEMENTED` | `IAM & Partner Mapping` | إدارة المستخدمين وكلمات المرور | `IAM & Auth` *(ضمن RLS أو `auth_email`)* |
| `user_branch_assignments` | `IMPLEMENTED` | `IAM & Partner Mapping` | إسناد وإلغاء إسناد الفروع | `IAM & Auth`, فلترة المشرفين |
| `permissions` | `PLANNED` | `IAM & Partner Mapping` | بذر الصلاحيات المرجعية | `IAM`, `Ingestion Ops` (`deps.py`) |
| `user_permissions` | `PLANNED` | `IAM & Partner Mapping` | منح وسحب الصلاحيات الصريح | `IAM`, `Ingestion Ops` (`AU-3`) |
| `delivery_partners` | `IMPLEMENTED` | `IAM & Partner Mapping` | تعريف وتحديث مصادر التوصيل (`is_platform_admin`) | `ordura_app`, `ordura_worker_parse`, `ordura_worker_apply`, `ordura_definer_auth` |
| `partner_api_credentials` | `DEPRECATED` | — *(مجمد للتحقق والترحيل فقط)* | لا كتابة تشغيلية (`NONE`) | `ordura_migrator` فقط أثناء الفحص التمهيدي |
| `integrations` | `PLANNED` | `IAM & Partner Mapping` | إنشاء وتفعيل/تعطيل التكامل المؤسسي | `IAM`, `ordura_definer_auth` (`Pre-Auth`), فحص `AU-5` في `T2` |
| `integration_credentials` | `PLANNED` | `IAM & Partner Mapping` | إصدار وتدوير وإبطال مفاتيح `AES-256-GCM` | `ordura_definer_auth` في `Pre-Auth` مقيداً بـ `key_prefix` فقط |
| `branch_partner_mappings` | `PLANNED UPDATE` | `IAM & Partner Mapping` | ربط وتفعيل/تعطيل `external_store_id` بالفرع | `IAM`, `Branch Resolver` في `T2`، `Analytics` |
| `security_audit_logs` | `IMPLEMENTED` | `IAM & Partner Mapping` | `INSERT` فقط (`Append-Only`) | `PLATFORM_SUPER_ADMIN`, `RESTAURANT_ADMIN` (لمؤسسته) |
| `menu_items` | `PLANNED` | `IAM & Partner Mapping` | إنشاء وتحديث أصناف المطعم | لوحة المطعم، والربط الاختياري في `Order Core` |
| `source_status_mapping_versions` | `PLANNED` | `Ingestion Module` | `INSERT` فقط لإصدار جديد (`MP-4`) | `Status Mapper` (`T2`), لوحة الإدارة |
| `source_status_mapping_entries` | `PLANNED` | `Ingestion Module` | `INSERT` فقط مع الإصدار (`MP-4`) | `Status Mapper` (`T2` باستعلام واحد `MP-3`) |
| `source_configs` | `PLANNED` | `Ingestion Module` | ضبط وتحديث إعدادات المصدر ومؤشر الإصدار النشط | `Status Mapper` وسياق `T2`, لوحة الإدارة |
| `raw_events` | `PLANNED` | `Ingestion Module` | `INSERT` (`T1/T1r`), تسوية `derive (L4)` (شاملةً `TM`), تصفير `raw_payload` (90d), حذف محكوم بالاحتفاظ (1y) | `PARSE_RAW` (`job.tenant_id` فقط), حالة الإيصال (بدون حمولة), `view_payload` (`T52`) |
| `processing_jobs` | `PLANNED` | `Ingestion Module` | `INSERT` (`T1/T1r`, `TP`), تحديثات `UPDATE (col_list)` مقيدة بالأعمدة التشغيلية لكل دور, وحذف `Purger` (1y) | `Workers`, مراقبة الاستقبال للمؤسسة |
| `job_attempt_history` | `PLANNED` | `Ingestion Module` | `INSERT` مفتوح في `TC` فقط (`ordura_worker_queue`), إغلاق وحيد لمرة واحدة (`Write-Once UPDATE` عندما `outcome IS NULL`), وحذف محكوم بالاحتفاظ في `Purger` (1y) | `Workers`, مراقبة التشغيل |
| `ingestion_audit_logs` | `PLANNED` | `Ingestion Module` | `INSERT` فقط داخل معاملة `TM` (`AU-1`, `AU-2`) | الإدارة المخولة |
| `orders` | `PLANNED` | `Order Core` | إنشاء وتحديث عبر بوابة `ordura_definer_order_core` في `T2` | `Order Query`, `Analytics`, `ML`, ودالة الأعمدة الـ 4 عبر `ordura_definer_releaser` |
| `order_items` | `PLANNED` | `Order Core` | إدراج واستبدال لقطة الأصناف داخل `T2` | `Order Query`, `Analytics`, `ML` |
| `order_status_history` | `PLANNED` | `Order Core` | `INSERT` فقط (`Append-Only`) داخل `T2` أو تحديث الموظف | `Order Query`, `Analytics` |
| `order_content_revisions` | `PLANNED` | `Order Core` | `INSERT` فقط للنسخة السابقة داخل `T2` (`D7`, `I10`) | مراجعة الطلبات المصرح بها |
| `order_content_revision_items` | `PLANNED` | `Order Core` | `INSERT` فقط لعناصر النسخة السابقة داخل `T2` | مراجعة الطلبات المصرح بها |

### 8.2 ربط المعاملات بالجداول وترتيب الأقفال الصارم (`L1 → L2 → L3 → L4`)
تلتزم جميع المعاملات بعزل `READ COMMITTED` وساعة قاعدة البيانات `clock_timestamp()` (`D15`) وترتيب الأقفال التصاعدي غير القابل للعكس (`TX-3`):

| المعاملة | دور الاتصال ومصنع الجلسة | الجداول / الدوال المقروءة | الجداول المكتوبة والأقفال المأخوذة بالترتيب |
| :---: | :--- | :--- | :--- |
| **`Pre-Auth`** | `ordura_app` -> `fn_preauth_lookup_credential` (`ordura_definer_auth`) | `integration_credentials` + `integrations` + `delivery_partners` (ببادئة `key_prefix` فقط؛ تُغلق قبل الحفظ) | لا كتابة إطلاقاً (`0 rows` عند فشل التوقيع `401` أو تجاوز المعدل `429`) |
| **`T1` / `T1r`** | `ordura_app` + `ordura.current_tenant_id` | `raw_events` (عند تعارض البصمة لإرجاع الإيصال الأول) | إدراج صفوف جديدة فقط: `raw_events` ثم `processing_jobs` (`QUEUED` في `T1`، و`REJECTED` في `T1r`) |
| **`TC`** | `ordura_worker_queue` (`queue_session_factory`) | `processing_jobs` (`SKIP LOCKED`) | **`L3`** (`processing_jobs` -> `RUNNING` + `attempt_token`) + `INSERT job_attempt_history` -> `COMMIT` فوري |
| **`HB`** | `ordura_worker_queue` (`heartbeat_autocommit_engine`) | — | **`L3`** (`UPDATE processing_jobs SET lease_expires_at` بشرط الرمز و`RUNNING` و`lease > clock_timestamp()`) |
| **`TP` / `ADAPTER_DRIFT` / `TPr`** | `ordura_worker_parse` + `ordura.current_tenant_id = job.tenant_id` | `raw_events` (شاملاً `raw_payload`), `delivery_partners`, `processing_jobs` | إدراج `APPLY_EVENT` (في `TP` الطبيعي فقط) -> **`L3`** (`CAS` على `PARSE_RAW`) + `job_attempt_history` -> **`L4`** (`raw_events` `derive`) |
| **`T2`** | `ordura_worker_apply` + `ordura.current_tenant_id = job.tenant_id` **أولاً** | `integrations` (`AU-5`), `delivery_partners`, `branch_partner_mappings`, `branches`, `source_configs` + `source_status_mapping_entries` | **`L1`** (`pg_advisory_xact_lock(hash64(ordering_key))`) -> **`L2`** (دوال `ordura_definer_order_core`: `orders` -> `order_items` -> `order_status_history` -> `order_content_revisions` -> `order_content_revision_items`) -> **`L3`** (`CAS` النهائي على `processing_jobs` + `job_attempt_history`) -> **`L4`** (`raw_events` `derive`) |
| **`TF`** | `ordura_worker_queue` | — | **`L3`** (`CAS` الفشل المؤقت على `processing_jobs` + `job_attempt_history`) -> **`L4`** (`raw_events` `derive`) |
| **`TR`** | `ordura_worker_queue` | `processing_jobs`, ودالة `fn_filter_existing_order_keys` (`ordura_definer_releaser` — 4 أعمدة مفتاح فقط) | **`L3`** (`SKIP LOCKED` + `CAS` أو حذف `job_attempt_history -> processing_jobs`) -> **`L4`** (`raw_events` بترتيب `id ASC` للتسوية أو التصفير أو الحذف) |
| **`TM`** | `ordura_app` + سياق المؤسسة/المنصة | `user_permissions` (في Backend), `processing_jobs` | **`L3`** (`processing_jobs` `CAS`) -> **`L4`** (`raw_events` `derive`) + `INSERT ingestion_audit_logs` (يفحص القيد المؤجل عند `COMMIT`) |

---

## 9. PostgreSQL Roles, Grants, RLS & T45

### 9.1 الفصل المعماري الخماسي بين الحسابات والأدوار والصلاحيات (`5-Layer Security Model`)

> [!IMPORTANT]
> **قواعد حظر الحسابات الفائقة وضوابط عضوية الأدوار (`Role Membership Rules`) دون تعارض:**
> 1. يُحظر منعاً باتاً استخدام حساب `postgres` أو أي حساب يمتلك `SUPERUSER` أو `BYPASSRLS` في اتصالات تشغيل خادم `FastAPI` أو أي عملية `Worker` أو في ملكية دوال `SECURITY DEFINER` أو في تشغيل اختبارات العزل.
> 2. **لا توجد أي عضوية أدوار إطلاقاً بين أدوار التشغيل الأربعة (`ordura_app`, `ordura_worker_*`) وملاك الدوال الثلاثة (`ordura_definer_*`) في أي اتجاه**، ولا توجد عضوية بين أدوار التشغيل بعضها ببعض؛ فلا يستطيع أي دور تشغيل تنفيذ `SET ROLE` إلى أي دور آخر.
> 3. **لا توجد أي عضوية أدوار بين ملاك الدوال الثلاثة بعضهم ببعض**، ولا يكون أي مالك دالة عضواً في أي دور آخر.
> 4. **الاستثناء الإداري الوحيد المقصود:** منح مالك الترحيلات والمخطط `ordura_migrator` وحده عضوية إدارية غير موروثة مقصورة على `SET ROLE` فقط في ملاك الدوال الثلاثة (`WITH INHERIT FALSE, SET TRUE, ADMIN FALSE`) لتمكينه حصراً من إنشاء وتحديث دوالهم وضبط صلاحياتهم الافتراضية داخل معاملات `Alembic` دون وراثة صلاحياتهم تلقائياً (`INHERIT FALSE`) ودون قدرة على تفويض عضويتهم لغيره (`ADMIN FALSE`).

| الطبقة | الهويات المعتمدة (8 أدوار في PostgreSQL) | خصائص PostgreSQL وعلاقات العضوية | المسؤولية الدقيقة وحدود العزل |
| :--- | :--- | :--- | :--- |
| **1. مالك المخطط والترحيلات (`Schema & Migration Owner`)** | 1) `ordura_migrator` (`PLANNED`) | `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT`<br>يملك المخطط `public` (`ALTER SCHEMA public OWNER TO ordura_migrator` بعد منح مؤقت ثم سحب فوري لصلاحية `CREATE ON DATABASE <target_database>` في التأسيس)، ولا يحمل صلاحية `CREATE ON DATABASE` دائمة، ويحمل الاستثناء الإداري الوحيد:<br>`GRANT ordura_definer_* TO ordura_migrator WITH INHERIT FALSE, SET TRUE, ADMIN FALSE` | المالك الفعلي الوحيد للمخطط `public` والجداول والمشغلات و`alembic_version`، ويُستخدم **حصراً** لتنفيذ ترحيلات `Alembic`؛ بصفته مالك `SCHEMA public` يمتلك `CREATE, USAGE` على المخطط `public` وحق منح وسحب `CREATE ON SCHEMA public` مؤقتاً داخل معاملة الترحيل دون الحاجة لـ `CREATE ON DATABASE` دائمة أو `WITH GRANT OPTION` خارجي، ويخضع لـ `FORCE RLS` في أي `DML`. |
| **2. ملاك الدوال الضيقة غير التفاعليين (`Definer Owners`)** | 2) `ordura_definer_order_core`<br>3) `ordura_definer_releaser`<br>4) `ordura_definer_auth`<br>*(`PROPOSED — Pending PoC`)* | **`NOLOGIN` `NOSUPERUSER` `NOCREATEDB` `NOCREATEROLE` `NOBYPASSRLS` `NOINHERIT`**<br>**لا عضوية بينهم ولا لأي دور تشغيل فيهم**؛ يحملون `USAGE` فقط على `public` خارج نافذة إنشاء الدالة داخل معاملة الترحيل (`0 CREATE` دائمة). | **ثلاثة أدوار منفصلة تماماً بلا وراثة:**<br>• `ordura_definer_order_core`: يملك دوال `T2` الأربع فقط تحت `FORCE RLS` أحادي المؤسسة (`current_tenant_id`).<br>• `ordura_definer_releaser`: يملك دالة `Releaser` فقط بصلاحية عمودية على الـ **4 أعمدة مفتاح** في `orders` دون أي عمود تجاري.<br>• `ordura_definer_auth`: يملك دالة `Pre-Auth` فقط تحت سياسة `FORCE RLS` مقيدة بـ `ordura.preauth_key_prefix`. |
| **3. حسابات وأدوار اتصال التشغيل (`Runtime DB Roles`)** | 5) `ordura_app`<br>6) `ordura_worker_queue`<br>7) `ordura_worker_parse`<br>8) `ordura_worker_apply` | `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT`<br>**بلا أي عضوية في أي دور آخر (لا عضو ولا مملوك)** | يتصل كل مصنع جلسات بحسابه مباشرةً، ويحمل `USAGE` فقط على `public` (**ممنوع كلياً من `CREATE` على أي مخطط دائم**). |
| **4. أدوار المستخدمين في التطبيق (`users.role`)** | `PLATFORM_SUPER_ADMIN`, `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR` (`IMPLEMENTED`) | فحص `RBAC` في `deps.py` + قيود ومشغلات `users` | تحدد نوع مستخدم البوابة دون استحداث أسماء أدوار جديدة. |
| **5. الصلاحيات النطاقية وسياسات الصفوف (`Permissions & RLS`)** | `permissions` + `user_permissions` + `CREATE POLICY ... TO <role>` | فحص الصلاحية في Backend (`AU-3`) + فرض النطاق في PostgreSQL (`FORCE RLS`) | تقييد الإجراءات الحساسة بالمنح الصريح وعزل الصفوف لكل دور ولكل عملية (`SELECT / INSERT / UPDATE / DELETE`). |

---

### 9.2 تصحيح ملكية المخطط `public` و`ALTER DEFAULT PRIVILEGES` والسحب الشامل (`Schema Ownership, Default Privileges & Clean-Slate Revocation`)

> [!WARNING]
> **القواعد الرسمية الحاكمة في `PostgreSQL 18` لملكية المخطط ومتطلب `CREATE ON DATABASE` وتفويض `CREATE` و`ALTER DEFAULT PRIVILEGES`:**
> 1. **لماذا لا تكفي `GRANT CREATE ON SCHEMA public TO ordura_migrator` العادية لتفويض ملاك الدوال (`ddl-schemas.html`, `sql-grant.html`):** في `PostgreSQL 18`، المالك الافتراضي للمخطط `public` هو الدور المدمج `pg_database_owner` (مالك قاعدة البيانات، وهو `postgres` ابتدائياً). حصول `ordura_migrator` على صلاحية `CREATE` عادية على `public` **لا يمنحه حق منح `CREATE` لدور آخر** (يفشل `GRANT CREATE` بدون مالك المخطط أو `WITH GRANT OPTION`). وبدلاً من ترك `WITH GRANT OPTION` مفوضة بشكل دائم، فإن الحل الإداري الأنظف والأقل صلاحيةً هو **نقل ملكية المخطط `public` نفسه إلى `ordura_migrator` (`ALTER SCHEMA public OWNER TO ordura_migrator`)** في خطوة التأسيس الإدارية لمرة واحدة، لأنه هو أصلاً المالك الحصري لجميع كائنات المخطط وترحيلاته.
> 2. **الشروط الرسمية لنقل ملكية المخطط في `PostgreSQL 18` والتمييز بين `CREATE ON DATABASE` و`CREATE ON SCHEMA public` (`sql-alterschema.html`, `ddl-schemas.html`):** وفق توثيق `PostgreSQL 18` الرسمي (`ALTER SCHEMA ... OWNER TO`)، يشترط نقل ملكية المخطط إلى دور جديد ثلاثة شروط (يتجاوزها حساب `SUPERUSER` تلقائياً، بينما تُفحص صراحةً عند التنفيذ بواسطة مالك قاعدة بيانات أو مسؤول `DBA` غير فائق في البيئات المدارة؛ لذا تُنفذ صراحةً لضمان القابلية للتنفيذ في جميع البيئات دون افتراضات ضمنية):
>    - أن يكون منفذ الأمر مالك المخطط الحالي (أو يمتلك الصلاحية الإدارية المناسبة).
>    - أن يكون منفذ الأمر قادراً على تنفيذ `SET ROLE` إلى المالك الجديد (`ordura_migrator`).
>    - **أن يمتلك الدور المالك الجديد (`ordura_migrator`) صلاحية `CREATE` على قاعدة البيانات المستهدفة (`CREATE ON DATABASE <target_database>`) لحظة تنفيذ `ALTER SCHEMA ... OWNER TO`.**
>    - **الفرق الجوهري وعدم الخلط بين الصلاحيتين:**
>      - **`CREATE ON DATABASE <target_database>`:** تتحكم في إنشاء **مخططات جديدة (`CREATE SCHEMA`)** على مستوى قاعدة البيانات واستيفاء شرط استلام ملكية المخطط في `ALTER SCHEMA ... OWNER TO`. لذلك تُمنح لـ `ordura_migrator` **مؤقتاً فقط** بواسطة `postgres / DBA` أثناء خطوة التأسيس، **وتُسحب منه فوراً (`REVOKE CREATE ON DATABASE <target_database> FROM ordura_migrator`)** عقب انتقال ملكية `public` مباشرةً، فلا يحتفظ `ordura_migrator` بأي صلاحية دائمة لإنشاء مخططات جديدة أو أي صلاحية غير موثقة على قاعدة البيانات نفسها.
>      - **`CREATE ON SCHEMA public`:** تتحكم في إنشاء **الكائنات داخل المخطط `public`** (الجداول، الفهارس، الدوال، المشغلات، الأنواع). وبمجرد انتقال ملكية `SCHEMA public` إلى `ordura_migrator`، يحتفظ بصفته مالك المخطط بصلاحيتي `CREATE` و`USAGE` على `public`؛ وبالتالي **فإن سحب `CREATE ON DATABASE` لا يمنع `ordura_migrator` مطلقاً من إنشاء أو تعديل الكائنات داخل `public` أو من منح وسحب `CREATE ON SCHEMA public` مؤقتاً لملاك الدوال داخل معاملات `Alembic` (`§9.5.أ`)**.
> 3. **شرط العضوية في `FOR ROLE` (`sql-alterdefaultprivileges.html`):** لا يستطيع `ordura_migrator` (`NOSUPERUSER`) تنفيذ `ALTER DEFAULT PRIVILEGES FOR ROLE postgres` أو `REVOKE ordura_app FROM postgres`؛ لذلك ينفذ `postgres / DBA` تطهير قواعد المرحلة الأولى لمرة واحدة في خطوة التأسيس (`Step 0`).
> 4. **انفصال الطبقة العالمية (`Global`) عن المخططية (`IN SCHEMA`):** المنح الافتراضي المدمج في PostgreSQL لـ `PUBLIC EXECUTE` على الدوال عالمي؛ فلا يلغيه `REVOKE ... IN SCHEMA public` وحده، بل يجب إلغاؤه عالمياً (بدون `IN SCHEMA`) ومخططياً (`IN SCHEMA public`) معاً.

#### أولاً: خطوة التأسيس الإدارية لمرة واحدة (`Bootstrap Prerequisite — المنفّذ: حساب التأسيس postgres / DBA خارج Alembic`)
تُنفذ هذه الخطوة الإدارية مرة واحدة فقط بواسطة `postgres / DBA` (أو الجهة الإدارية المخولة فعلياً على قاعدة البيانات المستهدفة `<target_database>`) قبل تشغيل ترحيلات المرحلة الثانية عبر `ordura_migrator`:
1. **إنشاء الأدوار الثمانية غير الفائقة ومنح عضوية `SET ROLE` الإدارية غير الموروثة لـ `ordura_migrator` وحده على ملاك الدوال الثلاثة:**
   ```sql
   -- يُنفذ بواسطة حساب التأسيس الإداري (postgres / DBA):
   -- 1) إنشاء ordura_migrator (LOGIN) وملاك الدوال الثلاثة (NOLOGIN) وأدوار التشغيل الأربعة (LOGIN) جميعها بـ NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT
   -- 2) الاستثناء الإداري الوحيد لعضوية الأدوار (SET فقط، بدون INHERIT وبدون ADMIN، ودون أي عضوية بين أدوار التشغيل وملاك الدوال):
   GRANT ordura_definer_order_core, ordura_definer_releaser, ordura_definer_auth
       TO ordura_migrator WITH INHERIT FALSE, SET TRUE, ADMIN FALSE;
   ```
2. **إزالة الصلاحيات الافتراضية القديمة المرتبطة بـ `postgres` (وأي دور منشئ قديم يظهر في `pg_default_acl`) وفك عضوية `ordura_app`:**
   ```sql
   ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON TABLES FROM ordura_app, PUBLIC;
   ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON SEQUENCES FROM ordura_app, PUBLIC;
   ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM ordura_app, PUBLIC;
   ALTER DEFAULT PRIVILEGES FOR ROLE postgres REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

   REVOKE ordura_app FROM postgres;
   ```
3. **المنح المؤقت لصلاحية `CREATE ON DATABASE`، ونقل ملكية المخطط `public` وكائنات المرحلة الأولى إلى `ordura_migrator`، ثم السحب الفوري لصلاحية `CREATE ON DATABASE` وقفل `public`:**
   > [!IMPORTANT]
   > **مساران منفصلان لاستيفاء شروط `ALTER SCHEMA ... OWNER TO` (`sql-alterschema.html`, `sql-grant.html`, `role-membership.html`) — ونطاق الدعم الفعلي:**
   > - **المسار A — `Bootstrap` بحساب `SUPERUSER` (المسار الوحيد المدعوم في هذا المشروع):** ينفذه مسؤول التأسيس المخوّل (`postgres` في البيئة المحلية المعتمدة `PostgreSQL 18.4` على `Windows 11` دون حاويات). حساب `SUPERUSER` يتجاوز تلقائياً شرطي ملكية المخطط و`SET ROLE`، لذلك **لا تُمنح أي عضوية مؤقتة إضافية**؛ ويقتصر التسلسل على منح `CREATE ON DATABASE` مؤقتاً لـ `ordura_migrator` ثم نقل الملكية ثم السحب الفوري (كتلة `SQL` أدناه). ويُصرَّح بأن هذا هو المسار المدعوم عملياً لأن بقية بنود `Step 0` نفسها (`ALTER DEFAULT PRIVILEGES FOR ROLE postgres` الذي يشترط عضوية المنفذ في `postgres`، و`REVOKE ordura_app FROM postgres`، و`ALTER TABLE ... OWNER TO` لجداول المرحلة الأولى المملوكة حالياً لـ `postgres`) تتطلب صلاحيات الدور `postgres` أو `SUPERUSER` في خط الأساس الحالي.
   > - **المسار B — `Bootstrap` بحساب غير فائق (`Non-Superuser`) — موثق كبديل مشروط غير مدعوم حتى يُثبت:** يغطي **خطوة نقل ملكية `SCHEMA public` وحدها** لبيئة يكون فيها مالك المخطط حساباً إدارياً غير فائق؛ ولا تدّعي الوثيقة أنه مسار `Bootstrap` كامل للمشروع، إذ تظل بنود `Step 0` الأخرى مشروطة بصلاحيات `postgres`. لا يُعتمد هذا المسار إلا بعد اجتياز `POC-04 (1-B)` وقرار صريح من المطور، وتسلسله القابل للتنفيذ موثق في البند `3-B` أدناه.
   ```sql
   -- المسار A (المدعوم): Executed by postgres / DBA (SUPERUSER) during bootstrap only.
   -- لا عضوية مؤقتة: SUPERUSER يتجاوز شرطي ملكية المخطط و SET ROLE.
   -- منح مؤقت لصلاحية CREATE على قاعدة البيانات المستهدفة لاستيفاء شرط PostgreSQL 18 الرسمي لنقل ملكية المخطط (sql-alterschema.html):
   GRANT CREATE ON DATABASE <target_database>
   TO ordura_migrator;

   -- نقل ملكية المخطط public إلى ordura_migrator ليملك قانونياً حق إدارة DDL داخل public ومنح/سحب CREATE ON SCHEMA public مؤقتاً في الترحيلات دون WITH GRANT OPTION دائم:
   ALTER SCHEMA public
   OWNER TO ordura_migrator;

   -- السحب الفوري لصلاحية CREATE على مستوى قاعدة البيانات حتى لا تبقى صلاحية دائمة لإنشاء مخططات جديدة لدى ordura_migrator:
   REVOKE CREATE ON DATABASE <target_database>
   FROM ordura_migrator;

   -- نقل ملكية الجداول التسعة القائمة ودالة prevent_audit_log_mutation() داخل public إلى ordura_migrator:
   -- ALTER TABLE public.<phase1_table> OWNER TO ordura_migrator;
   -- ALTER FUNCTION public.prevent_audit_log_mutation() OWNER TO ordura_migrator;

   REVOKE ALL ON SCHEMA public FROM PUBLIC;
   REVOKE ALL ON SCHEMA public FROM ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply,
       ordura_definer_order_core, ordura_definer_releaser, ordura_definer_auth;
   GRANT USAGE ON SCHEMA public TO ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply,
       ordura_definer_order_core, ordura_definer_releaser, ordura_definer_auth;
   ```
   *(ملاحظة: بعد سحب `CREATE ON DATABASE <target_database>` مباشرةً، لا يملك `ordura_migrator` صلاحية إنشاء مخططات جديدة في قاعدة البيانات، بينما يحتفظ بصفته المالك الجديد للمخطط `public` بصلاحيتي `CREATE, USAGE` الكاملتين لإنشاء وإدارة الكائنات داخل `public` فقط دون بقاء أي `WITH GRANT OPTION` لأي دور آخر ودون إضافة أي صلاحية لأدوار التشغيل أو ملاك الدوال).*

   **3-B. التسلسل البديل المشروط لنقل ملكية `public` بحساب غير فائق (المسار B — غير مدعوم حتى اجتياز `POC-04 (1-B)`):**
   - **الشروط الثلاثة الواجب استيفاؤها صراحةً (لا يتجاوزها أي حساب غير فائق):** (1) أن يكون منفذ `ALTER SCHEMA` — ويُرمز له `<bootstrap_schema_owner>` — هو المالك الحالي للمخطط `public` (مباشرةً، أو بصفته مالك قاعدة البيانات عبر الدور المدمج `pg_database_owner`) كما يُثبت في `Verify Gate` (`§11.1`) من `pg_namespace.nspowner`؛ (2) أن يستطيع `<bootstrap_schema_owner>` تنفيذ `SET ROLE ordura_migrator`؛ (3) أن يمتلك `ordura_migrator` صلاحية `CREATE ON DATABASE <target_database>` لحظة النقل.
   - **سلطة منح العضوية المؤقتة:** لا يُفترض أن أي حساب `DBA` غير فائق يستطيع منح العضوية تلقائياً؛ ففي `PostgreSQL 16+` (ومنها `18`) لا يمنح عضوية الدور `ordura_migrator` إلا `SUPERUSER` أو دور يحمل **`ADMIN OPTION`** على `ordura_migrator` (ويُرمز له `<membership_grantor>`)، ولا تكفي خاصية `CREATEROLE` وحدها. كما لا يمنح `CREATE ON DATABASE` إلا مالك قاعدة البيانات أو حامل هذه الصلاحية `WITH GRANT OPTION`.
   - **قيود صارمة:** يُحظر أن يكون `<bootstrap_schema_owner>` أياً من `ordura_app` أو أدوار `ordura_worker_*` أو ملاك `ordura_definer_*`؛ ولا تُمنح أي عضوية مؤقتة لأي من هذه الأدوار السبعة؛ وتُسحب العضوية المؤقتة و`CREATE ON DATABASE` فور النقل.
   ```sql
   -- المسار B (مشروط — غير مدعوم حتى اجتياز POC-04 (1-B)):
   -- (B-1) بواسطة <membership_grantor> (SUPERUSER أو حامل ADMIN OPTION على ordura_migrator):
   GRANT ordura_migrator TO <bootstrap_schema_owner>
   WITH INHERIT FALSE, SET TRUE, ADMIN FALSE;

   -- (B-2) بواسطة مالك قاعدة البيانات أو حامل CREATE ON DATABASE WITH GRANT OPTION:
   GRANT CREATE ON DATABASE <target_database>
   TO ordura_migrator;

   -- (B-3) بواسطة <bootstrap_schema_owner> (المالك الحالي لـ public):
   ALTER SCHEMA public
   OWNER TO ordura_migrator;

   -- (B-4) السحب الفوري لصلاحية CREATE على قاعدة البيانات:
   REVOKE CREATE ON DATABASE <target_database>
   FROM ordura_migrator;

   -- (B-5) بواسطة <membership_grantor> نفسه (مانح العضوية) أو SUPERUSER: سحب عضوية Bootstrap المؤقتة:
   REVOKE ordura_migrator FROM <bootstrap_schema_owner>;
   ```
   - **التحقق الإلزامي بعد أيٍّ من المسارين:** `pg_namespace.nspowner` للمخطط `public` يساوي `ordura_migrator`؛ و`has_database_privilege('ordura_migrator', '<target_database>', 'CREATE') = false`؛ وعدم وجود أي صف في `pg_auth_members` يمنح عضوية `ordura_migrator` لأي دور (بما فيه `<bootstrap_schema_owner>`)؛ وبقاء العضوية الوحيدة المعتمدة هي `ordura_migrator` في ملاك الدوال الثلاثة (`INHERIT FALSE, SET TRUE, ADMIN FALSE`) دون أي عضوية لأدوار التشغيل.

#### ثانياً: بروتوكول تطهير الصلاحيات داخل الترحيل الذري (`Migration Clean-Slate — المنفّذ: ordura_migrator`)
بما أن `ordura_migrator` أصبح مالك المخطط `public` ومالك الكائنات ويحمل `SET TRUE` على ملاك الدوال الثلاثة، فإنه ينفذ الأوامر التالية بنجاح كامل دون الحاجة إلى `SUPERUSER`:
1. **إلغاء الصلاحيات الافتراضية العالمية والمخططية لـ `ordura_migrator` وملاك الدوال الثلاثة قبل إنشاء أي كائن جديد:**
   ```sql
   -- أ) المستوى العالمي (بدون IN SCHEMA) لمنع PUBLIC EXECUTE على أي دالة جديدة منذ لحظة ولادتها:
   ALTER DEFAULT PRIVILEGES FOR ROLE ordura_migrator REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

   SET LOCAL ROLE ordura_definer_order_core;
   ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_order_core REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
   ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_order_core IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM PUBLIC;
   RESET ROLE;

   SET LOCAL ROLE ordura_definer_releaser;
   ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_releaser REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
   ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_releaser IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM PUBLIC;
   RESET ROLE;

   SET LOCAL ROLE ordura_definer_auth;
   ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_auth REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
   ALTER DEFAULT PRIVILEGES FOR ROLE ordura_definer_auth IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM PUBLIC;
   RESET ROLE;

   -- ب) المستوى المخططي (IN SCHEMA public) لـ ordura_migrator على الجداول والتسلسلات والدوال:
   ALTER DEFAULT PRIVILEGES FOR ROLE ordura_migrator IN SCHEMA public REVOKE ALL ON TABLES FROM PUBLIC, ordura_app;
   ALTER DEFAULT PRIVILEGES FOR ROLE ordura_migrator IN SCHEMA public REVOKE ALL ON SEQUENCES FROM PUBLIC, ordura_app;
   ALTER DEFAULT PRIVILEGES FOR ROLE ordura_migrator IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM PUBLIC, ordura_app;
   ```
2. **السحب الشامل لكافة الصلاحيات القائمة (`Blanket Clean-Slate REVOKE`) قبل إعادة المنح الانتقائي:**
   ```sql
   REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM PUBLIC,
       ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply,
       ordura_definer_order_core, ordura_definer_releaser, ordura_definer_auth;
   REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC,
       ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply,
       ordura_definer_order_core, ordura_definer_releaser, ordura_definer_auth;
   REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC,
       ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply,
       ordura_definer_order_core, ordura_definer_releaser, ordura_definer_auth;
   ```
3. **إعادة المنح الانتقائي الدقيق (`Explicit Least-Privilege Re-Grant`):** تُمنح الصلاحيات جدولاً بجدول وعموداً بعمود ودالةً بدالة وفق مصفوفتي القسمين `9.3.1` و`9.3.2` حصراً (بلا `TRUNCATE` لأي دور، وبقاء `alembic_version` و`partner_api_credentials` على `NONE` لكافة الأدوار السبعة).

---

### 9.3 مصفوفة الصلاحيات الفيزيائية الشاملة وتضييق أعمدة وعمليات الطابور والمحاولات (`Complete Role & Column-Level Grants`)

#### 9.3.1 المصفوفة الشاملة للصلاحيات عبر الأدوار الثمانية (`26 Physical Tables + 6 Gateway Functions`)

| الجدول / الدالة | `ordura_app` | `ordura_worker_queue` | `ordura_worker_parse` | `ordura_worker_apply` | `ordura_definer_order_core` | `ordura_definer_releaser` | `ordura_definer_auth` | `ordura_migrator` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `alembic_version` *(تقني)* | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | **Owner** (`ALL`) |
| **`partner_api_credentials` *(Quarantined)*** | **`NONE`** | **`NONE`** | **`NONE`** | **`NONE`** | **`NONE`** | **`NONE`** | **`NONE`** | **Owner** (`DDL` فقط؛ `0` سياسات `RLS`) |
| `tenants` | `SELECT, INSERT, UPDATE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| `branches` | `SELECT, INSERT, UPDATE` | `NONE` | `NONE` | `SELECT` | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| `users` | `SELECT, INSERT, UPDATE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| `user_branch_assignments` | `SELECT, INSERT, DELETE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| `permissions` | `SELECT` *(فقط)* | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | **Owner** *(يبذر 3 صفوف في `Expand` قبل تفعيل `FORCE RLS`)* |
| `user_permissions` | `SELECT, INSERT, DELETE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| `delivery_partners` | `SELECT, INSERT, UPDATE` | `NONE` | `SELECT` | `SELECT` | `NONE` | `NONE` | `SELECT (id, code, is_active)` | **Owner** (`DDL` فقط) |
| `integrations` | `SELECT, INSERT, UPDATE (is_active, clock_skew_suspected, updated_at)` | `NONE` | `NONE` | `SELECT (id, tenant_id, source_id, is_active)` | `NONE` | `NONE` | `SELECT (id, tenant_id, source_id, is_active)` | **Owner** (`DDL` + `Backfill` مؤقت حتمي يُحذف في `Contract`) |
| `integration_credentials` | `SELECT (id, tenant_id, integration_id, key_prefix, kek_version, is_active, is_revoked, revoked_at, expires_at, created_at, rotated_at)`, `INSERT`, `UPDATE (is_active, is_revoked, revoked_at, expires_at, rotated_at)` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | `SELECT (id, tenant_id, integration_id, key_prefix, encrypted_signing_secret, encryption_nonce, kek_version, is_active, is_revoked, expires_at)` | **Owner** (`DDL` فقط) |
| `branch_partner_mappings` | `SELECT, INSERT, UPDATE` | `NONE` | `NONE` | `SELECT` | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` + `Backfill` مؤقت حتمي يُحذف في `Contract`) |
| `security_audit_logs` | `SELECT, INSERT` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| `menu_items` | `SELECT, INSERT, UPDATE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| `source_status_mapping_versions` | `SELECT, INSERT` | `NONE` | `NONE` (`MP-1`) | `SELECT` (`MP-3`) | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| `source_status_mapping_entries` | `SELECT, INSERT` | `NONE` | `NONE` (`MP-1`) | `SELECT` (`MP-3`) | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| `source_configs` | `SELECT, INSERT, UPDATE` | `NONE` | `NONE` | `SELECT` (`MP-3`) | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| `raw_events` | `SELECT`, `INSERT` (`T1/T1r`), **`UPDATE (derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count, updated_at)`** *(لتسوية `L4` في `TM`)* | `SELECT` **(17 عموداً من أصل 18؛ حجب `raw_payload`)**، `UPDATE (derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count, raw_payload, payload_purged_at, updated_at)`، `DELETE` *(محكوم بالاحتفاظ)* | `SELECT` *(شاملاً `raw_payload` ضمن `job.tenant_id`)*، `UPDATE (adapter_version, derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count, updated_at)` | `SELECT (id, tenant_id, derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count, updated_at)` **(حجب `raw_payload` — `D14`)**، `UPDATE (derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count, updated_at)` | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| **`processing_jobs` *(29 عموداً)*** | `SELECT`, **`INSERT` (`PARSE_RAW` في `T1/T1r` فقط)**, **`UPDATE (8 أعمدة TM)`** *(انظر `§9.3.2`)* | `SELECT` **(28 عموداً من أصل 29؛ حجب `canonical_event`)**، **`UPDATE (13 عموداً تشغيلياً)`**، `DELETE` *(محكوم بـ `Purger`)* | `SELECT`, **`INSERT` (`APPLY_EVENT` في `TP` فقط)**, **`UPDATE (9 أعمدة PARSE)`** | `SELECT`, **`UPDATE (11 عموداً APPLY)`** | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| **`job_attempt_history` *(11 عموداً)*** | `SELECT` *(فقط)* | `SELECT`, **`INSERT`** (`TC` فقط), **`UPDATE (finished_at, outcome, error_code)`** *(إغلاق وحيد مرتبط بالمهمة)*, `DELETE` *(محكوم بـ `Purger`)* | `SELECT`, **`UPDATE (finished_at, outcome, error_code)`** *(إغلاق وحيد؛ بلا `INSERT` ولا `DELETE`)* | `SELECT`, **`UPDATE (finished_at, outcome, error_code, mapping_version_used)`** *(إغلاق وحيد؛ بلا `INSERT` ولا `DELETE`)* | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| `ingestion_audit_logs` | `SELECT, INSERT` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | **Owner** (`DDL` فقط) |
| **`orders`** | `SELECT` | **`NONE`** | **`NONE`** | **`NONE` (`T45`)** | `SELECT, INSERT, UPDATE` | **`SELECT (tenant_id, source_id, integration_id, external_order_id)`** *(فقط)* | `NONE` | **Owner** (`DDL` فقط) |
| **`order_items`** | `SELECT` | **`NONE`** | **`NONE`** | **`NONE` (`T45`)** | `SELECT, INSERT, DELETE` | **`NONE`** | `NONE` | **Owner** (`DDL` فقط) |
| **`order_status_history`** | `SELECT` | **`NONE`** | **`NONE`** | **`NONE` (`T45`)** | `SELECT, INSERT` | **`NONE`** | `NONE` | **Owner** (`DDL` فقط) |
| **`order_content_revisions`** | `SELECT` | **`NONE`** | **`NONE`** | **`NONE` (`T45`)** | `SELECT, INSERT` | **`NONE`** | `NONE` | **Owner** (`DDL` فقط) |
| **`order_content_revision_items`** | `SELECT` | **`NONE`** | **`NONE`** | **`NONE` (`T45`)** | `SELECT, INSERT` | **`NONE`** | `NONE` | **Owner** (`DDL` فقط) |
| `fn_preauth_lookup_credential` | **`EXECUTE`** | `NONE` | `NONE` | `NONE` | `NONE` | `NONE` | **Owner** | يدير الإنشاء الذري عبر `SET LOCAL ROLE` |
| `fn_filter_existing_order_keys` | `NONE` | **`EXECUTE`** | `NONE` | `NONE` | `NONE` | **Owner** | `NONE` | يدير الإنشاء الذري عبر `SET LOCAL ROLE` |
| دوال بوابة `T2` الأربع (`fn_t2_*`) | `NONE` | `NONE` | `NONE` | **`EXECUTE`** | **Owner** | `NONE` | `NONE` | يدير الإنشاء الذري عبر `SET LOCAL ROLE` |

---

#### 9.3.2 المصفوفة العمودية والعملياتية المفصلة لجدولي `processing_jobs` و`job_attempt_history`

##### أ. مصفوفة مطابقة الأعمدة الـ 29 لجدول `processing_jobs` (`11 ثابتة + 14 تشغيلية + 4 تتبع = 29 عموداً`)

| الفئة والمجموعة الفرعية | العدد الدقيق | الأعمدة الفيزيائية المشمولة (مطابقة 100% لقاموس `§5.2`) | `ordura_worker_queue` *(عابر للمؤسسات)* | `ordura_worker_parse` *(مؤسسة واحدة)* | `ordura_worker_apply` *(مؤسسة واحدة)* | `ordura_app` *(مؤسسة / مدير منصة)* | الحماية الفيزيائية الإضافية |
| :--- | :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| **1-أ. ثابتة (`Immutable`): الهوية والربط والإنشاء** | **`8`** | `id`, `tenant_id`, `source_id`, `integration_id`, `raw_event_id`, `job_type`, `event_ordinal`, `created_at` | `SELECT` فقط (**ممنوع `INSERT / UPDATE`**) | `SELECT`, `INSERT` (`APPLY_EVENT`) (**ممنوع `UPDATE`**) | `SELECT` فقط (**ممنوع `INSERT / UPDATE`**) | `SELECT`, `INSERT` (`PARSE_RAW`) (**ممنوع `UPDATE`**) | مستبعدة من `GRANT UPDATE` لكل الأدوار + `trg_jobs_immutable_cols_guard` |
| **1-ب. ثابتة (`Immutable`): مفاتيح الترتيب والوجود** | **`2`** | `ordering_key`, `external_order_id` | `SELECT` فقط (**ممنوع `UPDATE`**) | `SELECT`, `INSERT` (**ممنوع `UPDATE`**) | `SELECT` فقط (**ممنوع `UPDATE`**) | `SELECT`, `INSERT` (**ممنوع `UPDATE`**) | مستبعدة من `GRANT UPDATE` + `trg_jobs_immutable_cols_guard` |
| **1-ج. ثابتة (`Immutable`): جسم الحدث الموحد** | **`1`** | **`canonical_event`** (`JSONB`) | **`NONE` (محجوب عن `SELECT` وعن `UPDATE`)** | `SELECT`, `INSERT` (**ممنوع `UPDATE`**) | `SELECT` فقط (**ممنوع `UPDATE`**) | `SELECT`, `INSERT` (**ممنوع `UPDATE`**) | حجب عمودي عن `queue` + `trg_jobs_immutable_cols_guard` + `ck_jobs_canonical_event_presence` (`RT-1`) |
| **2-أ. تشغيلية (`Operational`): الجدولة والـ `Lease` والانتظار** | **`9`** | `run_at`, `attempt_no`, `failed_attempts`, `release_count`, `released_at`, `expires_at`, `attempt_token`, `locked_by`, `lease_expires_at` | **`UPDATE`:** التسعة (`TC`, `HB`, `TF`, `Reaper`, `Releaser`, `Sweeper`) | **`UPDATE`:** `(attempt_token, locked_by, lease_expires_at)` لمسح العقد | **`UPDATE`:** `(expires_at, attempt_token, locked_by, lease_expires_at)` (`T2`) | **`UPDATE`:** `(run_at, failed_attempts)` لإعادة الجدولة في `TM replay` | مقيدة بـ `ck_jobs_running_lease_fields` و`ck_jobs_counters_bounds` و`ck_jobs_waiting_fields` + `trg_jobs_state_transition_guard` |
| **2-ب. تشغيلية (`Operational`): الحالة والنتيجة والختم** | **`5`** | `state`, `last_outcome`, `reason_code`, `terminal_at`, `updated_at` | **`UPDATE`:** `(state, last_outcome, reason_code, updated_at)` **(4 أعمدة؛ ممنوع `terminal_at`)** | **`UPDATE`:** الخمسة (`TP`, `TPr`, `ADAPTER_DRIFT`) | **`UPDATE`:** الخمسة (`T2`) | **`UPDATE`:** الخمسة (`TM`: `replay` / `resolve_review`) | `jobs_runtime_update_guard_restrictive_rls` + `trg_jobs_state_transition_guard` + `trg_jobs_manual_audit_deferred` |
| **3. تتبع اختصاصي (`Traceability`)** | **`4`** | `adapter_version`, `mapping_version_used`, `order_id`, `replay_generation` | `SELECT` فقط (**ممنوع `UPDATE` على الأربعة**) | **`UPDATE (adapter_version)`** فقط (مرة واحدة عند التسجيل الأول) | **`UPDATE (mapping_version_used, order_id)`** فقط (`T2`) | **`UPDATE (replay_generation)`** فقط (`TM replay`) | فصل اختصاصي تام بين المراحل + منع تعديل `adapter_version` بعد تسجيله الأول |
| **المجموع الكلي المتطابق** | **`29`** | `8 + 2 + 1 (= 11 ثابتة) + 9 + 5 (= 14 تشغيلية) + 4 (= 4 تتبع) = 29 عموداً` | `SELECT (28)`, `UPDATE (13)`, `DELETE (Purger)` | `SELECT (29)`, `INSERT`, `UPDATE (9)` | `SELECT (29)`, `UPDATE (11)` | `SELECT (29)`, `INSERT`, `UPDATE (8)` | تطابق حسابي تام بلا تكرار أو إغفال مع `§4.3` و`§5.2` |

> **القوائم الحرفية لأوامر `GRANT UPDATE` على `processing_jobs`:**
> - `ordura_worker_queue` (**13 عموداً** = `9` من `2-أ` + `4` من `2-ب`): `UPDATE (state, run_at, attempt_no, failed_attempts, release_count, released_at, expires_at, attempt_token, locked_by, lease_expires_at, last_outcome, reason_code, updated_at)`
> - `ordura_worker_parse` (**9 أعمدة** = `3` من `2-أ` + `5` من `2-ب` + `1` من `3`): `UPDATE (state, attempt_token, locked_by, lease_expires_at, adapter_version, last_outcome, reason_code, terminal_at, updated_at)`
> - `ordura_worker_apply` (**11 عموداً** = `4` من `2-أ` + `5` من `2-ب` + `2` من `3`): `UPDATE (state, expires_at, attempt_token, locked_by, lease_expires_at, mapping_version_used, last_outcome, reason_code, order_id, terminal_at, updated_at)`
> - `ordura_app` (**8 أعمدة** = `2` من `2-أ` + `5` من `2-ب` + `1` من `3`): `UPDATE (state, run_at, failed_attempts, replay_generation, last_outcome, reason_code, terminal_at, updated_at)`

##### ب. مصفوفة تفكيك العمليات السبع لدور `ordura_worker_queue` وربطها بالـ `Lease` والصفوف المستهدفة
لا يعتمد عزل `ordura_worker_queue` على `GRANT UPDATE (column_list)` وحده ولا على سياسة `USING (true)` عامة؛ بل تقيد سياسة `jobs_worker_queue_lifecycle_update_rls` + السياسة التقييدية `jobs_runtime_update_guard_restrictive_rls` + المشغل `trg_jobs_state_transition_guard` كل عملية من العمليات السبع بشروط صفية وانتقالية مستقلة:

| العملية | `OLD.state` المسموح | `NEW.state` المسموح | شروط `attempt_token` و`locked_by` | شروط `lease_expires_at` (`clock_timestamp()`) | الأعمدة المتغيرة حصراً في العملية *(بقية الأعمدة يجب أن تطابق `OLD`)* | شروط `RLS` (`USING` / `WITH CHECK`) وضمان عدم التكرار أو التعديل بعد فقد العقد |
| :--- | :---: | :---: | :--- | :--- | :--- | :--- |
| **1. `TC` (`Claim`)** | `'QUEUED'` *(مع `OLD.run_at <= clock_timestamp()`)* | `'RUNNING'` | `OLD.attempt_token IS NULL` -> `NEW.attempt_token IS NOT NULL` (جديد)؛ `OLD.locked_by IS NULL` -> `NEW.locked_by` غير فارغ | `OLD.lease_expires_at IS NULL` -> `NEW.lease_expires_at > clock_timestamp()` | `state, attempt_no (= OLD + 1), attempt_token, locked_by, lease_expires_at, updated_at` | `RLS USING`: `state = 'QUEUED' AND run_at <= clock_timestamp()` · `FOR UPDATE SKIP LOCKED` يمنع استلام المهمة مرتين (`LK-1`) |
| **2. `HB` (`Heartbeat`)** | `'RUNNING'` | `'RUNNING'` | شرط الجملة `WHERE attempt_token = :token`؛ ويفرض المشغل **`NEW.attempt_token = OLD.attempt_token`** و**`NEW.locked_by = OLD.locked_by`** | يفرض المشغل **`OLD.lease_expires_at > clock_timestamp()`** و**`NEW.lease_expires_at > OLD.lease_expires_at`** (`LK-4`) | **`lease_expires_at, updated_at` فقط** *(يُرفض تغيير أي عمود ثالث أثناء بقاء `RUNNING`!)* | يستحيل تنفيذ `HB` لمهمة غير `RUNNING` أو بعد انتهاء صلاحية `lease_expires_at` أو بعد مسح الرمز بواسطة `Reaper` (`0 rows` -> `lease_lost`) |
| **3. `TF` (`Transient Failure`)** | `'RUNNING'` | `'QUEUED'` *(إذا `NEW.failed_attempts < 5`)* أو `'NEEDS_REVIEW'` *(عند `= 5`)* | تضبط المعاملة `SET LOCAL ordura.active_attempt_token = :token` ويفرض المشغل **`OLD.attempt_token = active_attempt_token`** ثم يمسح `NEW.attempt_token/locked_by := NULL` | لا يشترط بقاء المهلة إن لم يحصدها `Reaper` بعد (`Pipeline §5.1`)، ويمسح `NEW.lease_expires_at := NULL` | `state, run_at, failed_attempts (= OLD + 1), attempt_token, locked_by, lease_expires_at, last_outcome ('TRANSIENT_ERROR'), reason_code, updated_at` | إذا سبق `Reaper` أو استلم عامل جديد المهمة برمز جديد، يفشل شرط `OLD.attempt_token = active_attempt_token` و`WHERE` بـ `0 rows` فلا يكتب العامل القديم شيئاً |
| **4. `Reaper` (`Expired Lease`)** | `'RUNNING'` | `'QUEUED'` *(إذا `< 5`)* أو `'NEEDS_REVIEW'` *(عند `= 5`)* | لا يحتاج الرمز المسبق، ويمسح قسراً `NEW.attempt_token := NULL` و`NEW.locked_by := NULL` | يفرض المشغل **`OLD.lease_expires_at < clock_timestamp()`** مع `NEW.lease_expires_at := NULL` | `state, run_at, failed_attempts (= OLD + 1), attempt_token, locked_by, lease_expires_at, last_outcome ('LEASE_EXPIRED'), reason_code, updated_at` | لا يستطيع `Reaper` لمس مهمة ما زال عقدها سارياً؛ ومسحه للرمز يُفشل فوراً أي `CAS` لاحق من العامل المتجمد (`LK-2`, `LK-5`) |
| **5. `Releaser` (`Order Exists`)** | `'WAITING_FOR_ORDER'` *(مع **`OLD.release_count = 0`**)* | `'QUEUED'` | `OLD` و`NEW` كلاهما `NULL` | `OLD` و`NEW` كلاهما `NULL` *(مع مسح `NEW.expires_at := NULL`)* | `state, run_at, release_count (= 1), released_at, expires_at, updated_at` | `RLS USING`: `state = 'WAITING_FOR_ORDER' AND release_count = 0` + `SKIP LOCKED` + قيد `ck_jobs_counters_bounds` يمنع الإطلاق المزدوج قطعياً (`WR-2`, `IDM-8`) |
| **6. `Sweeper` (`Wait Timeout`)** | `'WAITING_FOR_ORDER'` *(مع **`OLD.expires_at < clock_timestamp()`**)* | `'NEEDS_REVIEW'` | `OLD` و`NEW` كلاهما `NULL` | `OLD` و`NEW` كلاهما `NULL` *(مع مسح `NEW.expires_at := NULL`)* | `state, expires_at, last_outcome ('NEEDS_REVIEW'), reason_code ('WAITING_TIMEOUT'), updated_at` | يفرض المشغل `OLD.expires_at < clock_timestamp()`؛ ولا ينافس `Releaser` إلا بـ `CAS` ذري يفوز فيه واحد فقط (`WR-6`) |
| **7. `Purger` (`1y Retention`)** | `IN ('SUCCEEDED', 'REJECTED', 'CANCELLED')` | *(حذف الصف `DELETE`)* | `OLD.attempt_token IS NULL` | `OLD.lease_expires_at IS NULL`؛ و**`OLD.terminal_at < clock_timestamp() - interval '1 year'`** | `DELETE` فقط بعد حذف `job_attempt_history` | `RLS FOR DELETE` + `trg_jobs_purger_delete_guard` يرفضان حذف أي وحدة عمرها أقل من سنة أو تضم مهمة غير منتهية أو `NEEDS_REVIEW` (`RT-1`, `RT-5`) |

> [!WARNING]
> **حدود الثقة الصريحة في `attempt_token` ودور `ordura_worker_queue` المشترك (`Fencing vs Process Identity`):**
> - **ما يضمنه `attempt_token` فعلياً (`Concurrency & Zombie-Worker Fencing`):** يمنع أي عامل متجمد أو متأخر (`GC Pause`, `SIGSTOP`, بطء الشبكة في `T10`, `T12`, `T13`) من إكمال مهمة أو تجديد عقدها أو تسجيل فشلها بعد انتهاء `lease_expires_at` أو استلامها من عامل آخر، لأن كل عملية عامل سليمة تحتفظ في ذاكرتها بالرمز الذي ولدته في `TC` وتفحصه عبر `CAS` و`ordura.active_attempt_token`.
> - **ما لا يدّعيه هذا التصميم:** بما أن جميع عمليات الـ `Worker` تشترك في الاتصال بالدور `ordura_worker_queue` الذي يملك `SELECT` على عمود `attempt_token` في `processing_jobs` و`job_attempt_history`، فإن `attempt_token` **ليس إثبات هوية تشفيري يعزل عملية `Worker` مخترقة بالكامل عن عملية `Worker` أخرى** تشترك معها في نفس بيانات اتصال `ordura_worker_queue`.
> - **حدود تقليص الأثر (`Blast-Radius Containment`) وما يتطلبه العزل الأقوى إن طُلب مستقبلاً:** حتى لو نُفذ استعلام خبيث عبر `ordura_worker_queue`، يظل عاجزاً بنيوياً عن قراءة `canonical_event` أو `raw_payload` أو جداول `Order Core` (`T45`)، وعاجزاً عن تعديل الأعمدة الـ 11 الثابتة، وعاجزاً عن وضع أي مهمة في `SUCCEEDED` أو `REJECTED` أو `CANCELLED`. أما العزل التشفيري بين عقد الـ `Workers` المنفصلة — إن طُلب مستقبلاً خارج نطاق `v0.3.1.1` — فسيتطلب تخزين تجزئة الرمز فقط (`attempt_token_sha256`) وإصدار الرمز الخام لمرة واحدة عبر دالة استلام ضيقة، أو تخصيص حساب PostgreSQL مستقل لكل عقدة عامل مقيد بـ `locked_by = SESSION_USER`.

##### ج. مصفوفة تشديد `job_attempt_history` وربط إغلاق المحاولة بالمهمة الأب والـ `Lease`

| العملية الوظيفية | الدور المخوّل | الصلاحية الممنوحة | شرط سياسة `RLS` (`PERMISSIVE` + `RESTRICTIVE`) | التحقق الصارم من ارتباط المهمة الأب والـ `Lease` في `trg_job_attempts_write_once_guard` |
| :--- | :--- | :--- | :--- | :--- |
| **1. إنشاء سجل المحاولة (`TC`)** | `ordura_worker_queue` **فقط** | `INSERT` | `WITH CHECK (outcome IS NULL AND finished_at IS NULL AND error_code IS NULL AND mapping_version_used IS NULL)` | يتحقق المشغل من صف المهمة الأب `pj` المطابق لـ `(NEW.tenant_id, NEW.job_id)`: يجب أن تكون **`pj.state = 'RUNNING'`** و**`pj.attempt_no = NEW.attempt_no`** و**`pj.attempt_token = NEW.attempt_token`** و**`pj.locked_by = NEW.worker_id`** و**`pj.lease_expires_at > clock_timestamp()`**. |
| **2-أ. إغلاق المحاولة بواسطة العامل المالك للعقد (`TP / TPr / T2 / TF`)** | • `ordura_worker_parse` (`3 cols`)<br>• `ordura_worker_apply` (`4 cols`)<br>• `ordura_worker_queue` (`3 cols` في `TF` فقط) | `UPDATE (finished_at, outcome, error_code [, mapping_version_used])` | `RESTRICTIVE`: `USING (outcome IS NULL AND finished_at IS NULL)` و`WITH CHECK (outcome IS NOT NULL AND finished_at IS NOT NULL)` + `tenant_id = TENANT_CTX` لـ `parse/apply` | 1) يمنع استخدام `NEW.outcome = 'LEASE_EXPIRED'` (محجوز للـ `Reaper`)، ويقصر `ordura_worker_queue` في هذا المسار على `outcome IN ('TRANSIENT_ERROR', 'LEASE_LOST')`.<br>2) يفرض تطابق **`OLD.attempt_token = NULLIF(current_setting('ordura.active_attempt_token', true), '')::uuid`**.<br>3) يفرض تطابق `OLD.attempt_no = pj.attempt_no` وأن تكون المعاملة الجارية قد أثبتت ملكية الرمز في `CAS` على المهمة الأب `pj` (مع ثبوت **`OLD_pj.lease_expires_at > clock_timestamp()`** في `TP/TPr/T2` قبل مسح رمز `pj` في نفس المعاملة). |
| **2-ب. إغلاق المحاولة بواسطة `Reaper` بعد انتهاء العقد (`TR`)** | `ordura_worker_queue` **فقط** | `UPDATE (finished_at, outcome, error_code)` | نفس قيد `RESTRICTIVE` (`OLD.outcome IS NULL` -> `NEW.outcome IS NOT NULL`) | 1) يقبل **`NEW.outcome = 'LEASE_EXPIRED'`** حصراً.<br>2) يتحقق من المهمة الأب `pj` لنفس `(OLD.tenant_id, OLD.job_id, OLD.attempt_no)`: إما أن `pj.state = 'RUNNING' AND pj.attempt_token = OLD.attempt_token AND pj.lease_expires_at < clock_timestamp()` (عند التحديث ضمن `CTE` واحد)، أو أن `Reaper` قد حصد `pj` للتو في نفس المعاملة (`pj.last_outcome = 'LEASE_EXPIRED' AND pj.attempt_token IS NULL` الذي لا يسمح به مشغل `processing_jobs` إلا بعد إثبات `OLD_pj.lease_expires_at < clock_timestamp()`). وبذلك يؤدي `Reaper` وظيفته كاملةً دون ثغرة إغلاق عقد سارٍ. |
| **3. قراءة سجل المحاولات** | `app`, `queue`, `parse`, `apply` | `SELECT` | `Tenant-scoped` لـ `parse/apply/app`؛ `Cross-tenant` لـ `queue` | لا يحتوي حمولات خام أو أسرار أو أعمدة تجارية؛ وأي صف أُغلق (`outcome IS NOT NULL`) يستحيل تعديله مجدداً. |
| **4. حذف الاحتفاظ (`Purger` — 1y)** | `ordura_worker_queue` **فقط** | `DELETE` | `USING (outcome IS NOT NULL AND finished_at < clock_timestamp() - interval '1 year')` | `trg_job_attempts_purger_delete_guard` يرفض الحذف ما لم تكن جميع مهام الوحدة الأب نهائية في `('SUCCEEDED', 'REJECTED', 'CANCELLED')` و`max(terminal_at) < clock_timestamp() - interval '1 year'` (`RT-1`, `RT-4`, `RT-5`). |

##### د. قاعدة تقاطع سياسات `PERMISSIVE` (`OR`) و`RESTRICTIVE` (`AND`) في `PostgreSQL 18` (`ddl-rowsecurity.html`)
وفق توثيق `PostgreSQL 18` الرسمي، يحسب المحرك صلاحية الصف لكل أمر وفق المعادلة:
`(تقاطع AND لجميع سياسات RESTRICTIVE المنطبقة) AND (اتحاد OR لجميع سياسات PERMISSIVE المنطبقة)`.
وبناءً عليه يلتزم هذا المخطط بقاعدتين صارمتين:
1. **حظر وجود أي سياسة `PERMISSIVE` عامة بـ `USING (true)` إلى جانب سياسة أضيق لنفس الدور والأمر:** استُبدلت سياسة `jobs_worker_queue_update_rls` القديمة بالكامل بسياسة `jobs_worker_queue_lifecycle_update_rls` المقيدة بالحالات غير النهائية المؤهلة فقط، وقُسمت سياسة إدراج `ordura_app` على `processing_jobs` إلى سياستي `T1` و`T1r` فقط دون أي سياسة إدراج عامة.
2. **استخدام سياسات `AS RESTRICTIVE` للضوابط المشتركة العابرة للأدوار:** أُضيفت `jobs_runtime_update_guard_restrictive_rls` على `processing_jobs` (لمنع أي دور تشغيل من تحديث صف في `SUCCEEDED` أو `CANCELLED` ولفرض اقتران حقول العقد بحالة `RUNNING` عبر `AND`)، وأُضيفت `jah_open_only_restrictive_rls` على `job_attempt_history` (لفرض `OLD.outcome IS NULL` و`NEW.outcome IS NOT NULL` عبر `AND` على جميع الأدوار).

---

### 9.4 مصفوفة تغطية سياسات `PostgreSQL RLS` الكاملة وحوكمة متغيرات السياق (`Complete RLS Matrix & Context Trust Model`)

> [!IMPORTANT]
> **الاختصارات التعبيرية المستخدمة في مصفوفة `§9.4.1` (تُكتب كاملةً في SQL الفعلي):**
> - **`TENANT_CTX`**: `NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid` *(يعيد `NULL` عند الغياب أو الفراغ -> `0 rows` `Fail-Closed`)*.
> - **`IS_SUPER_ADMIN`**: `(pg_catalog.current_setting('ordura.is_platform_admin', true) = 'true')` *(تُفحص لدور `ordura_app` فقط؛ لا وجود لها في أي سياسة لأي `Worker` أو `Definer`!)*.
> - **`PREAUTH_PREFIX`**: `NULLIF(pg_catalog.current_setting('ordura.preauth_key_prefix', true), '')`.

#### 9.4.1 مصفوفة التغطية الشاملة لكافة الجداول (26 جدولاً) والأدوار الثمانية

| # | الجدول | `RLS` / `FORCE` | الدور المخوّل | العمليات الممنوحة (`§9.3`) | اسم ونوع سياسة `RLS` (`PERMISSIVE` افتراضياً ما لم يُذكر `RESTRICTIVE`) | نطاق أمر السياسة | شرط `USING` | شرط `WITH CHECK` | نطاق الوصول (`Scope`) |
| :---: | :--- | :---: | :--- | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | `alembic_version` | `NO` / `NO` | `ordura_migrator` *(فقط؛ `NONE` للبقية)* | `ALL` *(جدول تقني لإصدار الترحيل)* | — *(غير خاضع لـ RLS)* | — | — | — | `System-scoped` *(Migration Metadata)* |
| 2 | `partner_api_credentials` *(Quarantined)* | **`YES` / `YES`** | `NONE` *(لجميع الأدوار الـ 7؛ و`ordura_migrator` مالك DDL فقط)* | `NONE` | **لا توجد أي سياسة (`Default-Deny`)** | — | — *(يرفض أي DML بـ `0 rows`)* | — | `System-scoped` *(Quarantined Fail-Closed)* |
| 3 | `tenants` | `YES` / `YES` | `ordura_app` | `SELECT, INSERT, UPDATE` | `tenants_tenant_isolation_policy` | `FOR ALL` | `IS_SUPER_ADMIN OR id = TENANT_CTX` | `IS_SUPER_ADMIN` *(يمنع المستأجر من إنشاء مؤسسة أو تعديل سجل المؤسسة)* | `Tenant-scoped` (`SELECT`) / `System-scoped` (`Write`) |
| 4 | `branches` | `YES` / `YES` | `ordura_app` | `SELECT, INSERT, UPDATE` | `branches_tenant_isolation_policy` | `FOR ALL` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `Tenant-scoped` *(+ SuperAdmin)* |
| 4 | `branches` | `YES` / `YES` | `ordura_worker_apply` | `SELECT` | `branches_worker_apply_select_rls` | `FOR SELECT` | `tenant_id = TENANT_CTX` | — | `Tenant-scoped` *(Single-Tenant Strict)* |
| 5 | `users` | `YES` / `YES` | `ordura_app` | `SELECT, INSERT, UPDATE` | `users_tenant_isolation_policy` | `FOR ALL` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` *(مع `trg_users_role_permission_guard` لمنع تغيير `tenant_id`)* | `Tenant-scoped` *(+ SuperAdmin)* |
| 5 | `users` | `YES` / `YES` | `ordura_app` | `SELECT` *(لحل البريد وقت الدخول فقط)* | `users_auth_email_select_rls` | **`FOR SELECT`** | `NULLIF(pg_catalog.current_setting('ordura.auth_email', true), '') IS NOT NULL AND LOWER(email) = LOWER(pg_catalog.current_setting('ordura.auth_email', true))` | — *(مقصورة على `SELECT` فلا تسمح بـ `INSERT/UPDATE` إطلاقاً)* | `System-scoped` *(Single-Email Login Lookup)* |
| 6 | `user_branch_assignments` | `YES` / `YES` | `ordura_app` | `SELECT, INSERT, DELETE` | `uba_tenant_isolation_policy` | `FOR ALL` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `Tenant-scoped` *(+ SuperAdmin)* |
| 7 | `permissions` | `YES` / `YES` | `ordura_app` *(والبذر لـ `ordura_migrator` قبل `FORCE RLS`)* | `SELECT` *(فقط)* | `permissions_app_select_rls` | `FOR SELECT` | `true` *(كتالوج ثابت من 3 رموز صلاحيات عامة بلا بيانات مستأجرين)* | — | `System-scoped` *(Static Capability Catalog)* |
| 8 | `user_permissions` | `YES` / `YES` | `ordura_app` | `SELECT, INSERT, DELETE` | `user_permissions_app_isolation_rls` | `FOR ALL` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `Tenant-scoped` *(+ SuperAdmin)* |
| 9 | `delivery_partners` | `YES` / `YES` | `ordura_app` | `SELECT` | `dp_app_select_rls` | `FOR SELECT` | `true` *(كتالوج مصادر التوصيل على مستوى المنصة)* | — | `System-scoped` |
| 9 | `delivery_partners` | `YES` / `YES` | `ordura_app` | `INSERT` | `dp_app_admin_insert_rls` | `FOR INSERT` | — | `IS_SUPER_ADMIN` | `System-scoped` *(SuperAdmin Only)* |
| 9 | `delivery_partners` | `YES` / `YES` | `ordura_app` | `UPDATE` | `dp_app_admin_update_rls` | `FOR UPDATE` | `IS_SUPER_ADMIN` | `IS_SUPER_ADMIN` | `System-scoped` *(SuperAdmin Only)* |
| 9 | `delivery_partners` | `YES` / `YES` | `ordura_worker_parse` | `SELECT` | `dp_worker_parse_select_rls` | `FOR SELECT` | `true` *(قراءة اسم المحول ورمز المصدر في `PARSE_RAW`)* | — | `System-scoped` |
| 9 | `delivery_partners` | `YES` / `YES` | `ordura_worker_apply` | `SELECT` | `dp_worker_apply_select_rls` | `FOR SELECT` | `true` *(قراءة بيانات المصدر في `T2`)* | — | `System-scoped` |
| 9 | `delivery_partners` | `YES` / `YES` | `ordura_definer_auth` | `SELECT (id, code, is_active)` | `dp_definer_auth_select_rls` | `FOR SELECT` | `is_active = true` | — | `System-scoped` *(Active Source in Pre-Auth)* |
| 10 | `integrations` | `YES` / `YES` | `ordura_app` | `SELECT, INSERT, UPDATE (3 cols)` | `integrations_app_isolation_rls` | `FOR ALL` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` *(+ `trg_integrations_immutable_cols_guard`)* | `Tenant-scoped` *(+ SuperAdmin)* |
| 10 | `integrations` | `YES` / `YES` | `ordura_worker_apply` | `SELECT (id, tenant_id, source_id, is_active)` | `integrations_worker_apply_select_rls` | `FOR SELECT` | `tenant_id = TENANT_CTX` *(للتحقق من تطابق المؤسسة `AU-5` في `T2`)* | — | `Tenant-scoped` *(Single-Tenant Strict)* |
| 10 | `integrations` | `YES` / `YES` | `ordura_definer_auth` | `SELECT (id, tenant_id, source_id, is_active)` | `integrations_definer_auth_select_rls` | `FOR SELECT` | `is_active = true AND PREAUTH_PREFIX IS NOT NULL AND EXISTS (SELECT 1 FROM public.integration_credentials ic WHERE ic.tenant_id = integrations.tenant_id AND ic.integration_id = integrations.id AND ic.key_prefix = PREAUTH_PREFIX AND ic.is_active = true AND ic.is_revoked = false)` | — | `System-scoped` *(Single-Prefix Pre-Auth)* |
| 10 | `integrations` | `YES` / `YES` | `ordura_migrator` *(مؤقت في `Backfill` و`Validate` فقط)* | Owner (`SELECT, INSERT, UPDATE` أثناء الترحيل) | `integrations_migrator_backfill_rls` *(تُحذف بـ `DROP POLICY` في `Contract`)* | `FOR ALL` | `pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true'` | `pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true'` | `System-scoped` *(Temporary Migration Only)* |
| 11 | `integration_credentials` | `YES` / `YES` | `ordura_app` | `SELECT (11 non-secret cols), INSERT, UPDATE (5 cols)` | `int_creds_app_isolation_rls` | `FOR ALL` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `Tenant-scoped` *(+ SuperAdmin)* |
| 11 | `integration_credentials` | `YES` / `YES` | `ordura_definer_auth` | `SELECT (10 cols incl. AES-GCM secret)` | `int_creds_definer_auth_prefix_rls` | `FOR SELECT` | `PREAUTH_PREFIX IS NOT NULL AND key_prefix = PREAUTH_PREFIX AND is_active = true AND is_revoked = false AND (expires_at IS NULL OR expires_at > pg_catalog.clock_timestamp())` | — | `System-scoped` *(Single-Prefix Pre-Auth)* |
| 12 | `branch_partner_mappings` | `YES` / `YES` | `ordura_app` | `SELECT, INSERT, UPDATE` | `bpm_tenant_isolation_policy` | `FOR ALL` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` *(حُذف `current_partner_id` القديم)* | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `Tenant-scoped` *(+ SuperAdmin)* |
| 12 | `branch_partner_mappings` | `YES` / `YES` | `ordura_worker_apply` | `SELECT` | `bpm_worker_apply_select_rls` | `FOR SELECT` | `tenant_id = TENANT_CTX` | — | `Tenant-scoped` *(Single-Tenant Strict)* |
| 12 | `branch_partner_mappings` | `YES` / `YES` | `ordura_migrator` *(مؤقت في `Backfill` و`Validate` فقط)* | Owner (`SELECT, UPDATE` أثناء الترحيل) | `bpm_migrator_backfill_rls` *(تُحذف بـ `DROP POLICY` في `Contract`)* | `FOR ALL` | `pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true'` | `pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true'` | `System-scoped` *(Temporary Migration Only)* |
| 13 | `security_audit_logs` | `YES` / `YES` | `ordura_app` | `SELECT` | `audit_logs_select_policy` | `FOR SELECT` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | — | `Tenant-scoped` *(+ SuperAdmin)* |
| 13 | `security_audit_logs` | `YES` / `YES` | `ordura_app` | `INSERT` | `audit_logs_insert_policy` | `FOR INSERT` | — | `IS_SUPER_ADMIN OR (TENANT_CTX IS NOT NULL AND tenant_id = TENANT_CTX) OR (TENANT_CTX IS NULL AND (tenant_id IS NULL OR (NULLIF(pg_catalog.current_setting('ordura.auth_email', true), '') IS NOT NULL AND EXISTS (SELECT 1 FROM public.users u WHERE LOWER(u.email) = LOWER(pg_catalog.current_setting('ordura.auth_email', true)) AND u.tenant_id = security_audit_logs.tenant_id))))` | `Tenant-scoped` *(+ Verified Pre-Auth Audit)* |
| 14 | `menu_items` | `YES` / `YES` | `ordura_app` | `SELECT, INSERT, UPDATE` | `menu_items_app_isolation_rls` | `FOR ALL` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `Tenant-scoped` *(+ SuperAdmin)* |
| 15 | `source_status_mapping_versions` | `YES` / `YES` | `ordura_app` | `SELECT`, `INSERT` | `ssmv_app_select_rls` + `ssmv_app_admin_insert_rls` | `FOR SELECT` / `FOR INSERT` | `SELECT`: `true` | `INSERT`: `IS_SUPER_ADMIN` | `System-scoped` *(SuperAdmin Publish)* |
| 15 | `source_status_mapping_versions` | `YES` / `YES` | `ordura_worker_apply` | `SELECT` | `ssmv_worker_apply_select_rls` | `FOR SELECT` | `true` (`MP-3`) | — | `System-scoped` |
| 16 | `source_status_mapping_entries` | `YES` / `YES` | `ordura_app` | `SELECT`, `INSERT` | `ssme_app_select_rls` + `ssme_app_admin_insert_rls` | `FOR SELECT` / `FOR INSERT` | `SELECT`: `true` | `INSERT`: `IS_SUPER_ADMIN` | `System-scoped` *(SuperAdmin Publish)* |
| 16 | `source_status_mapping_entries` | `YES` / `YES` | `ordura_worker_apply` | `SELECT` | `ssme_worker_apply_select_rls` | `FOR SELECT` | `true` (`MP-3`) | — | `System-scoped` |
| 17 | `source_configs` | `YES` / `YES` | `ordura_app` | `SELECT, INSERT, UPDATE` | `sc_app_select_rls` + `sc_app_admin_insert_rls` + `sc_app_admin_update_rls` | `FOR SELECT` / `INSERT` / `UPDATE` | `SELECT`: `true` · `UPDATE`: `IS_SUPER_ADMIN` | `INSERT` & `UPDATE`: `IS_SUPER_ADMIN` | `System-scoped` *(SuperAdmin Config)* |
| 17 | `source_configs` | `YES` / `YES` | `ordura_worker_apply` | `SELECT` | `sc_worker_apply_select_rls` | `FOR SELECT` | `true` (`MP-3`) | — | `System-scoped` |
| 18 | `raw_events` | `YES` / `YES` | `ordura_app` | `SELECT`, `INSERT`, `UPDATE (6 derive cols)` | `raw_events_app_select_rls` + `raw_events_app_insert_rls` + `raw_events_app_tm_update_rls` | `FOR SELECT` / `INSERT` / `UPDATE` | `SELECT` & `UPDATE`: `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `INSERT`: `tenant_id = TENANT_CTX AND raw_payload IS NOT NULL AND payload_purged_at IS NULL AND ((derived_state = 'RECEIVED' AND final_reason IS NULL) OR (derived_state = 'REJECTED' AND final_reason = 'MALFORMED_JSON'))` · `UPDATE`: `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `Tenant-scoped` *(+ SuperAdmin in TM/Ops)* |
| 18 | `raw_events` | `YES` / `YES` | `ordura_worker_queue` | `SELECT (17 cols; no raw_payload)`, `UPDATE (8 derive/purge cols)`, `DELETE` | `raw_events_worker_queue_select_rls` + `raw_events_worker_queue_update_rls` + `raw_events_worker_queue_delete_rls` | `FOR SELECT` / `UPDATE` / `DELETE` | `SELECT` & `UPDATE`: `true` *(محجوب `raw_payload`)* · `DELETE`: `received_at < pg_catalog.clock_timestamp() - interval '1 year'` | `UPDATE`: `derived_state IN ('RECEIVED', 'PARSED', 'NEEDS_REVIEW', 'SETTLED', 'REJECTED')` *(مع حارس `trg_raw_events_payload_guard` المانع لكتابة غير `NULL` في `raw_payload`)* | **`Cross-tenant`** *(Queue Maintenance & Purge Only)* |
| 18 | `raw_events` | `YES` / `YES` | `ordura_worker_parse` | `SELECT (incl. raw_payload)`, `UPDATE (7 cols)` | `raw_events_worker_parse_select_rls` + `raw_events_worker_parse_update_rls` | `FOR SELECT` / `UPDATE` | `tenant_id = TENANT_CTX` | `UPDATE`: `tenant_id = TENANT_CTX` | `Tenant-scoped` *(Single-Tenant Strict)* |
| 18 | `raw_events` | `YES` / `YES` | `ordura_worker_apply` | `SELECT (8 cols; no raw_payload)`, `UPDATE (6 cols)` | `raw_events_worker_apply_select_rls` + `raw_events_worker_apply_update_rls` | `FOR SELECT` / `UPDATE` | `tenant_id = TENANT_CTX` | `UPDATE`: `tenant_id = TENANT_CTX` | `Tenant-scoped` *(Single-Tenant Strict)* |
| 19 | `processing_jobs` | `YES` / `YES` | `ordura_app`, `ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply` | *(حارس مشترك مقيد بـ `AND` لجميع أدوار التشغيل)* | **`jobs_runtime_update_guard_restrictive_rls` (`AS RESTRICTIVE`)** | **`FOR UPDATE`** | **`state NOT IN ('SUCCEEDED', 'CANCELLED')`** | **`(state = 'RUNNING' AND attempt_token IS NOT NULL AND locked_by IS NOT NULL AND lease_expires_at IS NOT NULL) OR (state <> 'RUNNING' AND attempt_token IS NULL AND locked_by IS NULL AND lease_expires_at IS NULL)`** | `System-wide Restrictive Guard` *(يُدمج بـ `AND`)* |
| 19 | `processing_jobs` | `YES` / `YES` | `ordura_app` | `SELECT`, `UPDATE (8 TM cols)` | `jobs_app_select_rls` + `jobs_app_tm_update_rls` | `FOR SELECT` / `UPDATE` | `SELECT`: `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` · `UPDATE`: `(IS_SUPER_ADMIN OR tenant_id = TENANT_CTX) AND state IN ('REJECTED', 'NEEDS_REVIEW')` | `UPDATE`: `(IS_SUPER_ADMIN OR tenant_id = TENANT_CTX) AND state IN ('QUEUED', 'CANCELLED')` | `Tenant-scoped` *(+ SuperAdmin in TM/Ops)* |
| 19 | `processing_jobs` | `YES` / `YES` | `ordura_app` | **`INSERT` (مسار `T1` السليم فقط)** | **`jobs_app_insert_t1_rls`** | **`FOR INSERT`** | — | **`tenant_id = TENANT_CTX AND job_type = 'PARSE_RAW' AND state = 'QUEUED' AND reason_code IS NULL AND last_outcome IS NULL AND terminal_at IS NULL AND attempt_no = 0 AND failed_attempts = 0 AND replay_generation = 0 AND release_count = 0 AND event_ordinal IS NULL AND ordering_key IS NULL AND external_order_id IS NULL AND canonical_event IS NULL AND attempt_token IS NULL AND locked_by IS NULL AND lease_expires_at IS NULL AND expires_at IS NULL AND released_at IS NULL AND adapter_version IS NULL AND mapping_version_used IS NULL AND order_id IS NULL`** | `Tenant-scoped` *(Intake T1 `PARSE_RAW` Only)* |
| 19 | `processing_jobs` | `YES` / `YES` | `ordura_app` | **`INSERT` (مسار `T1r` المرفوض نحوياً فقط)** | **`jobs_app_insert_t1r_rls`** | **`FOR INSERT`** | — | **`tenant_id = TENANT_CTX AND job_type = 'PARSE_RAW' AND state = 'REJECTED' AND reason_code = 'MALFORMED_JSON' AND (last_outcome IS NULL OR last_outcome = 'REJECTED_PARSE') AND terminal_at IS NOT NULL AND attempt_no = 0 AND failed_attempts = 0 AND replay_generation = 0 AND release_count = 0 AND event_ordinal IS NULL AND ordering_key IS NULL AND external_order_id IS NULL AND canonical_event IS NULL AND attempt_token IS NULL AND locked_by IS NULL AND lease_expires_at IS NULL AND expires_at IS NULL AND released_at IS NULL AND adapter_version IS NULL AND mapping_version_used IS NULL AND order_id IS NULL`** | `Tenant-scoped` *(Intake T1r `MALFORMED_JSON` Only)* |
| 19 | `processing_jobs` | `YES` / `YES` | `ordura_worker_queue` | `SELECT (28 cols; no canonical_event)`, `UPDATE (13 cols)`, `DELETE` | `jobs_worker_queue_select_rls` + **`jobs_worker_queue_lifecycle_update_rls`** + `jobs_worker_queue_delete_rls` | `FOR SELECT` / `UPDATE` / `DELETE` | `SELECT`: `true` · **`UPDATE`:** **`(state = 'QUEUED' AND run_at <= pg_catalog.clock_timestamp()) OR (state = 'RUNNING') OR (state = 'WAITING_FOR_ORDER' AND (release_count = 0 OR expires_at < pg_catalog.clock_timestamp()))`** · `DELETE`: `state IN ('SUCCEEDED', 'REJECTED', 'CANCELLED') AND terminal_at < pg_catalog.clock_timestamp() - interval '1 year'` | **`UPDATE`:** **`state IN ('RUNNING', 'QUEUED', 'NEEDS_REVIEW') AND terminal_at IS NULL`** *(مقترن بـ `trg_jobs_state_transition_guard` لفرض الـ `Lease` والرمز والعملية)* | **`Cross-tenant`** *(Bounded Non-Terminal Lifecycle & >1y Purge)* |
| 19 | `processing_jobs` | `YES` / `YES` | `ordura_worker_parse` | `SELECT`, `INSERT`, `UPDATE (9 cols)` | `jobs_worker_parse_select_rls` + `jobs_worker_parse_insert_rls` + `jobs_worker_parse_update_rls` | `FOR SELECT` / `INSERT` / `UPDATE` | `SELECT`: `tenant_id = TENANT_CTX` · `UPDATE`: `tenant_id = TENANT_CTX AND job_type = 'PARSE_RAW' AND state = 'RUNNING' AND lease_expires_at > pg_catalog.clock_timestamp()` | `INSERT`: `tenant_id = TENANT_CTX AND job_type = 'APPLY_EVENT' AND state = 'QUEUED' AND attempt_no = 0 AND failed_attempts = 0 AND replay_generation = 0 AND release_count = 0 AND reason_code IS NULL AND terminal_at IS NULL` · `UPDATE`: `tenant_id = TENANT_CTX AND job_type = 'PARSE_RAW' AND state IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW')` | `Tenant-scoped` *(Single-Tenant Strict)* |
| 19 | `processing_jobs` | `YES` / `YES` | `ordura_worker_apply` | `SELECT`, `UPDATE (11 cols)` | `jobs_worker_apply_select_rls` + `jobs_worker_apply_update_rls` | `FOR SELECT` / `UPDATE` | `SELECT`: `tenant_id = TENANT_CTX` · `UPDATE`: `tenant_id = TENANT_CTX AND job_type = 'APPLY_EVENT' AND state = 'RUNNING' AND lease_expires_at > pg_catalog.clock_timestamp()` | `UPDATE`: `tenant_id = TENANT_CTX AND job_type = 'APPLY_EVENT' AND state IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'WAITING_FOR_ORDER')` | `Tenant-scoped` *(Single-Tenant Strict)* |
| 20 | `job_attempt_history` | `YES` / `YES` | `ordura_worker_queue`, `ordura_worker_parse`, `ordura_worker_apply` | *(حارس مشترك مقيد بـ `AND` لمنع تعديل الصفوف المكتملة)* | **`jah_open_only_restrictive_rls` (`AS RESTRICTIVE`)** | **`FOR UPDATE`** | **`outcome IS NULL AND finished_at IS NULL`** | **`outcome IS NOT NULL AND finished_at IS NOT NULL`** | `System-wide Restrictive Guard` *(Write-Once via `AND`)* |
| 20 | `job_attempt_history` | `YES` / `YES` | `ordura_app` | `SELECT` | `jah_app_select_rls` | `FOR SELECT` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | — | `Tenant-scoped` *(+ SuperAdmin)* |
| 20 | `job_attempt_history` | `YES` / `YES` | `ordura_worker_queue` | `SELECT`, `INSERT`, `UPDATE (3 cols)`, `DELETE` | `jah_worker_queue_select_rls` + `jah_worker_queue_tc_insert_rls` + `jah_worker_queue_close_update_rls` + `jah_worker_queue_purge_delete_rls` | `FOR SELECT` / `INSERT` / `UPDATE` / `DELETE` | `SELECT`: `true` · `UPDATE`: `outcome IS NULL` · `DELETE`: `outcome IS NOT NULL AND finished_at < pg_catalog.clock_timestamp() - interval '1 year'` | `INSERT`: `outcome IS NULL AND finished_at IS NULL AND error_code IS NULL AND mapping_version_used IS NULL` · `UPDATE`: **`outcome IN ('TRANSIENT_ERROR', 'LEASE_LOST', 'LEASE_EXPIRED') AND finished_at IS NOT NULL`** *(محكوم بـ `trg_job_attempts_write_once_guard`)* | **`Cross-tenant`** *(Parent-Verified Open, TF/Reaper Close, >1y Purge)* |
| 20 | `job_attempt_history` | `YES` / `YES` | `ordura_worker_parse` | `SELECT`, `UPDATE (3 cols)` | `jah_worker_parse_select_rls` + `jah_worker_parse_close_update_rls` | `FOR SELECT` / `UPDATE` | `SELECT`: `tenant_id = TENANT_CTX` · `UPDATE`: `tenant_id = TENANT_CTX AND outcome IS NULL` | `UPDATE`: `tenant_id = TENANT_CTX AND outcome IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'LEASE_LOST') AND finished_at IS NOT NULL` | `Tenant-scoped` *(Single-Tenant Write-Once)* |
| 20 | `job_attempt_history` | `YES` / `YES` | `ordura_worker_apply` | `SELECT`, `UPDATE (4 cols)` | `jah_worker_apply_select_rls` + `jah_worker_apply_close_update_rls` | `FOR SELECT` / `UPDATE` | `SELECT`: `tenant_id = TENANT_CTX` · `UPDATE`: `tenant_id = TENANT_CTX AND outcome IS NULL` | `UPDATE`: `tenant_id = TENANT_CTX AND outcome IN ('SUCCEEDED', 'REJECTED', 'NEEDS_REVIEW', 'WAITING', 'LEASE_LOST') AND finished_at IS NOT NULL` | `Tenant-scoped` *(Single-Tenant Write-Once)* |
| 21 | `ingestion_audit_logs` | `YES` / `YES` | `ordura_app` | `SELECT, INSERT` | `ial_app_select_rls` + `ial_app_insert_rls` | `FOR SELECT` / `INSERT` | `SELECT`: `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `INSERT`: `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | `Tenant-scoped` *(+ SuperAdmin in TM)* |
| 22 | `orders` | `YES` / `YES` | `ordura_app` | `SELECT` | `orders_app_select_rls` | `FOR SELECT` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | — | `Tenant-scoped` *(+ SuperAdmin)* |
| 22 | `orders` | `YES` / `YES` | `ordura_definer_order_core` | `SELECT, INSERT, UPDATE` | `orders_definer_order_core_rls` | `FOR ALL` | `tenant_id = TENANT_CTX` *(أحادي المؤسسة صارم بدون `IS_SUPER_ADMIN`)* | `tenant_id = TENANT_CTX` | `Tenant-scoped` *(Single-Tenant T2 Gateway)* |
| 22 | `orders` | `YES` / `YES` | `ordura_definer_releaser` | **`SELECT (tenant_id, source_id, integration_id, external_order_id)`** | `orders_definer_releaser_keys_rls` | `FOR SELECT` | `true` *(مقترن بحجب عمودي صارم لكل الأعمدة التجارية — 4 أعمدة مفتاح فقط)* | — | **`Cross-tenant`** *(Releaser 4-Key Existence Only)* |
| 23 | `order_items` | `YES` / `YES` | `ordura_app` | `SELECT` | `order_items_app_select_rls` | `FOR SELECT` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | — | `Tenant-scoped` *(+ SuperAdmin)* |
| 23 | `order_items` | `YES` / `YES` | `ordura_definer_order_core` | `SELECT, INSERT, DELETE` | `order_items_definer_order_core_rls` | `FOR ALL` | `tenant_id = TENANT_CTX` | `tenant_id = TENANT_CTX` | `Tenant-scoped` *(Single-Tenant T2 Gateway)* |
| 24 | `order_status_history` | `YES` / `YES` | `ordura_app` | `SELECT` | `osh_app_select_rls` | `FOR SELECT` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | — | `Tenant-scoped` *(+ SuperAdmin)* |
| 24 | `order_status_history` | `YES` / `YES` | `ordura_definer_order_core` | `SELECT, INSERT` | `osh_definer_order_core_rls` | `FOR ALL` | `tenant_id = TENANT_CTX` | `tenant_id = TENANT_CTX` | `Tenant-scoped` *(Single-Tenant T2 Gateway)* |
| 25 | `order_content_revisions` | `YES` / `YES` | `ordura_app` | `SELECT` | `ocr_app_select_rls` | `FOR SELECT` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | — | `Tenant-scoped` *(+ SuperAdmin)* |
| 25 | `order_content_revisions` | `YES` / `YES` | `ordura_definer_order_core` | `SELECT, INSERT` | `ocr_definer_order_core_rls` | `FOR ALL` | `tenant_id = TENANT_CTX` | `tenant_id = TENANT_CTX` | `Tenant-scoped` *(Single-Tenant T2 Gateway)* |
| 26 | `order_content_revision_items` | `YES` / `YES` | `ordura_app` | `SELECT` | `ocri_app_select_rls` | `FOR SELECT` | `IS_SUPER_ADMIN OR tenant_id = TENANT_CTX` | — | `Tenant-scoped` *(+ SuperAdmin)* |
| 26 | `order_content_revision_items` | `YES` / `YES` | `ordura_definer_order_core` | `SELECT, INSERT` | `ocri_definer_order_core_rls` | `FOR ALL` | `tenant_id = TENANT_CTX` | `tenant_id = TENANT_CTX` | `Tenant-scoped` *(Single-Tenant T2 Gateway)* |

#### 9.4.2 ضوابط التحقق من الاتساق والاستثناءات المقصودة وسياسة `Backfill` الحتمية الموحدة

1. **تطابق `1:1` بين `GRANT` و`RLS` دون فجوات ودون إبطال بـ `OR`:** كل صلاحية في `§9.3.1` تقابلها سياسة `RLS` في `§9.4.1` تسمح بالعملية المحددة فقط؛ ولا توجد أي سياسة `INSERT` تسمح لـ `ordura_app` بإدراج `APPLY_EVENT` أو حالة غير `T1/T1r`، ولا توجد أي سياسة `PERMISSIVE` واسعة بـ `USING (true)` تُبطل سياسة أضيق على `UPDATE` أو `INSERT` أو `DELETE`.
2. **حصر الاستثناءات العابرة للمؤسسات (`Cross-tenant`) في دورين وظيفيين فقط:**
   - `ordura_worker_queue` على الجداول الثلاثة (`raw_events`, `processing_jobs`, `job_attempt_history`) فقط: محكوم بحجب `raw_payload` و`canonical_event`، وبسياسة `jobs_worker_queue_lifecycle_update_rls` غير النهائية + `jobs_runtime_update_guard_restrictive_rls` + المشغلات الرابطة بالـ `Lease` والمهمة الأب (`§9.3.2`).
   - `ordura_definer_releaser` على `orders` فقط: محكوم بـ `GRANT SELECT (tenant_id, source_id, integration_id, external_order_id)` دون أي عمود تجاري خامس (`T45`).
3. **السياسة الموحدة والحتمية لـ `Backfill` على مستوى الزوج المتميز `DISTINCT (tenant_id, source_id)` واستثناء جدول `permissions` (`متطابقة مع القسم §11.2`):**
   - **استثناء `permissions`:** يُبذر في `Stage 1 (Expand)` بواسطة `ordura_migrator` قبل تفعيل `ENABLE + FORCE RLS` في نفس معاملة `Expand`، فلا يحتاج سياسة `Backfill`.
   - **حصر سياسة `Backfill` بجدولي `integrations` و`branch_partner_mappings`:** مقيدة حصراً بـ **`TO ordura_migrator`** (وهو حد المصادقة الأمني الفعلي، بينما يمثل `ordura.migration_backfill_active = 'true'` صمام أمان تشغيلي إضافي)، مع **إلزام الحتمية التامة على مستوى كل زوج متميز `DISTINCT (tenant_id, source_id)` حيث `source_id = branch_partner_mappings.delivery_partner_id`** تحت قفل تنسيق معاملي يمنع إنشاء تكامل مكرر لنفس الزوج دون فرض `UNIQUE(tenant_id, source_id)` دائم: (`match_count = 0` -> تجميع `bool_or(bpm.is_active)` على مستوى جميع فروع الزوج وإنشاء سجل `Integration` واحد فقط للزوج وربط كل سجلات فروعه به؛ `match_count = 1` -> ربط جميع سجلات فروع الزوج بالتكامل الوحيد المطابق؛ `match_count > 1` -> حظر الاختيار العشوائي أو `LIMIT 1` أو `MIN(id)` واشتراط تعيين صريح لكل سجل من `migration_bpm_integration_overrides` وإيقاف `Validate` عند بقاء أي سجل غير معيّن أو غير مطابق للمؤسسة والمصدر كما في `§11.2`)، ثم حذف السياستين نهائياً بـ `DROP POLICY` في `Stage 4 (Contract)`.

---

#### 9.4.3 حوكمة متغيرات سياق `RLS`، حدود الثقة في `Custom GUCs` عبر جميع أدوار التشغيل، وتحليل التهديدات (`RLS Context Governance & Trust Boundaries`)

> [!WARNING]
> **مبدأ صريح لحدود الثقة الأمنية (`Custom GUC != Cryptographic Identity Proof`):**  
> في `PostgreSQL 18` القياسي، متغيرات الجلسة المخصصة (`ordura.*`) التي تُضبط عبر `SET LOCAL` أو `pg_catalog.set_config(..., true)` **ليست شهادة هوية مشفرة غير قابلة للتزوير بذاتها**؛ فأي اتصال قاعدة بيانات يملك القدرة على تنفيذ جمل SQL عشوائية غير موثوقة (`Arbitrary SQL Execution` أو `Stacked-Query SQLi` أو عملية خادم/عامل مخترقة تحمل بيانات الاتصال) يستطيع استدعاء `set_config` لتغيير قيمها داخل معاملته.  
> **تمييز أمني جوهري:** يجب التفريق بوضوح بين **(1) الثقة التشغيلية في كود التطبيق والعمال السليم (`Trusted Application/Worker Code + Parameterized SQL` وفق `A13`)** حيث تحمي `FORCE RLS` بالكامل من الأخطاء البرمجية في كتابة الاستعلامات (مثل نسيان شرط `WHERE tenant_id = ...`) ومن تسرب السياق عبر `Connection Pool`، وبين **(2) الحماية من تنفيذ SQL عشوائي تحت حساب اتصال مخترق (`Compromised DB Connection`)** حيث **لا تمنع `FORCE RLS` وحدها الوصول العابر للمؤسسات إذا كان شرط السياسة نفسه يعتمد على `Custom GUC` يستطيع ذلك الاتصال تغييره**؛ وفي هذا السيناريو المتطرف يتحدد سقف الأثر الفعلي حصراً بما تفرضه **صلاحيات الجداول والأعمدة والدوال (`GRANT`) + السياسات التقييدية للحالات (`RESTRICTIVE RLS`) + المشغلات الفيزيائية (`Triggers`)** ما لم تُعتمد آلية إثبات تشفيري مستقل (`OD-08`).

##### أ. حوكمة متغيرات السياق الستة وتمايز حدود الثقة عبر أدوار التشغيل الأربعة

**1. جدول حوكمة متغيرات السياق الستة ودورة حياتها وعزل `Connection Pool`:**

| متغير السياق (`Custom GUC`) | مصدر الحقيقة الموثوق للقيمة (في التشغيل السليم) | الدور المسموح له بضبطه تشغيلياً | متى يُضبط ومتى يُعاد ضبطه (`Lifecycle & Pool Isolation`) | السياسات/المشغلات التي تقرؤه وحدود الثقة عند اختراق الاتصال |
| :--- | :--- | :--- | :--- | :--- |
| `ordura.current_tenant_id` | • `T-Portal / TM`: توكن `JWT` موثق في `deps.py` + فحص `users.tenant_id` النشط (أو المؤسسة المستهدفة لمدير المنصة في `TM`).<br>• `T1 / T1r`: سجل `Integration` المثبت بتوقيع `HMAC` في `Pre-Auth`.<br>• `TP / T2`: حقل `job.tenant_id` للمهمة المستلمة (مع فحص `AU-5` في `T2`). | `ordura_app`, `ordura_worker_parse`, `ordura_worker_apply` | يُحقن بمعامل معلمي `set_config(..., true)` فور `BEGIN`؛ **ويُمحى ذرياً وتلقائياً في محرك PostgreSQL فور `COMMIT` أو `ROLLBACK`** قبل عودة الاتصال إلى `SQLAlchemy AsyncEngine Pool` (ومعه `clear_rls_context` الدفاعي). غيابه يعيد `NULL` -> `0 rows` (`Fail-Closed`). | سياسات الجداول متعددة المستأجرين (`ordura_app`, `parse`, `apply`, `ordura_definer_order_core`). **حد الثقة:** اتصال مخترق لأي من الأدوار الثلاثة يستطيع تغييره إلى `<another_tenant_id>` ضمن حدود صلاحيات `GRANT` لذلك الدور (`§9.4.3.ب–د`). |
| `ordura.is_platform_admin` | تحقق `deps.py` من توكن `JWT` صالح **ومطابقته لسجل نشط في `public.users` يحمل `role = 'PLATFORM_SUPER_ADMIN' AND tenant_id IS NULL AND is_active = true`**. | `ordura_app` فقط *(في مسارات المنصة و`TM` حصراً؛ لا يُضبط أبداً في `Intake` أو أي `Worker`)* | يُضبط بـ `set_config('ordura.is_platform_admin', 'true', true)` داخل معاملة الطلب الإداري فقط، وينتهي تلقائياً عند `COMMIT / ROLLBACK` فلا يتسرب لأي طلب تالٍ في الـ `Pool`. | سياسات `ordura_app` الإدارية فقط (**لا تقرؤه أي سياسة لأي `Worker` أو لأي دور `SECURITY DEFINER`**). **حد الثقة:** اتصال `ordura_app` مخترق يستطيع ضبطه بـ `'true'` وفتح عمليات `IS_SUPER_ADMIN` الممنوحة لـ `ordura_app` (`§9.4.3.د`). |
| `ordura.auth_email` | البريد الإلكتروني المنظف في طلب `POST /api/v1/auth/login` فقط لحل معضلة البحث قبل معرفة المؤسسة. | `ordura_app` فقط *(داخل معاملة تسجيل الدخول في `auth.py`)* | `is_local = true` داخل معاملة الدخول فقط وينتهي بانتهائها. | مقصور حصراً على `users_auth_email_select_rls` (**`FOR SELECT` فقط**) وفحص الانتماء في `audit_logs_insert_policy`؛ لا يخول أي `UPDATE` أو `INSERT` على `users`. |
| `ordura.preauth_key_prefix` | بادئة المفتاح العلنية في ترويسة طلب `Intake` قبل المصادقة. | **داخل جسم الدالة `fn_preauth_lookup_credential` (`ordura_definer_auth`) فقط** | يُضبط محلياً داخل معاملة `Pre-Auth` القصيرة للقراءة فقط، وتُغلق المعاملة بالكامل قبل فحص `HMAC` وقبل فتح `T1/T1r`. | مقصور حصراً على سياسات `ordura_definer_auth`؛ لو ضبطه `ordura_app` مباشرةً فلن يرى شيئاً لأن `ordura_app` لا يملك `SELECT` على الأعمدة السرية ولا تنطبق عليه سياسة `ordura_definer_auth`. |
| `ordura.active_attempt_token` | رمز `attempt_token` العشوائي المستلم في `TC` والمحفوظ في ذاكرة عملية الـ `Worker` للمهمة الجارية. | `ordura_worker_parse` (`TP/TPr`), `ordura_worker_apply` (`T2`), `ordura_worker_queue` (`TF`) | `is_local = true` في مطلع معاملة إنهاء المحاولة وينتهي عند `COMMIT / ROLLBACK`. | يُفحص في مشغلي `trg_jobs_state_transition_guard` و`trg_job_attempts_write_once_guard`. **حد الثقة:** يمنع سباقات التزامن والعامل المتجمد، لكن أي اتصال مخترق يملك `SELECT` على صف المهمة الجارية يستطيع قراءة `attempt_token` وضبط المتغير به. |
| `ordura.migration_backfill_active` | أمر صريح داخل سكربت ترحيل المرحلة الثانية فقط. | `ordura_migrator` فقط | `is_local = true` داخل معاملتي `Backfill` و`Validate`، وتُحذف سياستاه بـ `DROP POLICY` في `Contract`. | مقصور بـ `TO ordura_migrator` على `integrations` و`branch_partner_mappings` مؤقتاً (حد المصادقة الفعلي هو الدور `ordura_migrator` نفسه). |

**2. مصفوفة تمايز وظيفة السياق وحدود الثقة الأمنية عبر أدوار التشغيل الأربعة (`Runtime Role Trust Matrix`):**

| الدور التشغيلي | وظيفة السياق في التشغيل السليم (`A13`) | حدود الثقة الواجب تقييمها عند افتراض تنفيذ SQL عشوائي تحت اتصال مخترق |
| :--- | :--- | :--- |
| **`ordura_app`** | عزل طلبات مستخدمي المؤسسات، استقبال `Intake (T1/T1r)`، وتنفيذ عمليات المنصة والمراجعة اليدوية (`TM`). | إمكانية استدعاء `set_config` لتغيير `ordura.current_tenant_id` و/أو رفع `ordura.is_platform_admin = 'true'` و`ordura.auth_email`، مما يفتح كافة القراءات والكتابات العابرة للمؤسسات الممنوحة جدولياً وعمودياً لـ `ordura_app` عبر سياسات `IS_SUPER_ADMIN` (`§9.4.3.د`). |
| **`ordura_worker_parse`** | معالجة مهام `PARSE_RAW` وقراءة `raw_events` وإدراج `APPLY_EVENT` ضمن `job.tenant_id`. | إمكانية استدعاء `set_config` لتغيير `ordura.current_tenant_id` إلى مؤسسة أخرى (ومعه `ordura.active_attempt_token`)، والوصول إلى `raw_events` (شاملاً `raw_payload`) و`processing_jobs` التابعة لتلك المؤسسة ضمن حدود صلاحيات `ordura_worker_parse` (`§9.4.3.ب`). |
| **`ordura_worker_apply`** | تطبيق `CanonicalEvent` على `Order Core` داخل معاملة `T2` ضمن `job.tenant_id`. | إمكانية استدعاء `set_config` لتغيير `ordura.current_tenant_id` إلى مؤسسة أخرى، وقراءة `integrations` (`AU-5`) و`branch_partner_mappings` و`canonical_event` لتلك المؤسسة، **واستدعاء دوال بوابة `T2` الأربع (`fn_t2_*`) في سياق تلك المؤسسة بتمرير `p_tenant_id` مطابق**، مع بقاء `SELECT` المباشر على الأعمدة التجارية لـ `Order Core` محجوباً فيزيائياً (`§9.4.3.ج`). |
| **`ordura_worker_queue`** | إدارة دورة حياة الطابور المركزي عبر المؤسسات (`TC`, `HB`, `TF`, `Reaper`, `Releaser`, `Sweeper`, `Purger`). | **الوصول العابر للمؤسسات على بيانات حالة الطابور مقصود بالتصميم (`v0.3.1.1`)** ولا يعتمد على `current_tenant_id` أو `is_platform_admin`؛ بينما `attempt_token` (ومعه `ordura.active_attempt_token`) آلية عزل تزامن (`Fencing`) ضد العمال المتأخرين، **وليست شهادة هوية تشفيرية تعزل عملية عامل مخترقة عن بقية العمال المشتركين في حساب `ordura_worker_queue`**، مع بقاء `raw_payload` و`canonical_event` و`Order Core` محجوبة عمودياً وجدولياً عنه (`§9.3.2.ب`). |

##### ب. تحليل أثر تغيير `ordura.current_tenant_id` في اتصال مخترق لدور `ordura_worker_parse`

عند افتراض سيناريو يمتلك فيه اتصال يعمل ببيانات اعتماد `ordura_worker_parse` القدرة على تنفيذ SQL عشوائي ويستدعي:
```sql
SELECT pg_catalog.set_config('ordura.current_tenant_id', '<another_tenant_id>', true);
```
فإن `FORCE RLS` وحدها لا تمنع الوصول إلى صفوف `<another_tenant_id>` في الجداول التي تمنح `ordura_worker_parse` صلاحية عليها وتعتمد سياستها على `tenant_id = TENANT_CTX`، ويتوزع الأثر الدقيق كما يلي:

1. **الأثر على `raw_events` وعمود `raw_payload`:**
   - **ما ينكشف أو يصبح متاحاً:** تنطبق سياسة `raw_events_worker_parse_select_rls` (`tenant_id = TENANT_CTX`) فيتمكن الاتصال من **قراءة (`SELECT`) جميع الأعمدة الـ 18 لصفوف `raw_events` التابعة لـ `<another_tenant_id>`، بما في ذلك بايتات الحمولة الخام غير المصفّرة (`raw_payload`) و`filtered_headers`**. كما تسمح `raw_events_worker_parse_update_rls` بتحديث الأعمدة الـ **7** الممنوحة لتسوية الحالة والتتبع (`adapter_version, derived_state, final_reason, succeeded_jobs_count, rejected_jobs_count, cancelled_jobs_count, updated_at`) ضمن قيود `CHECK`.
   - **ما يبقى محمياً فيزيائياً:** يُرفض أي `INSERT` أو `DELETE` على `raw_events` (`permission denied` لعدم وجود `GRANT`)، ويُرفض تعديل أو تصفير `raw_payload` أو `payload_sha256` أو `signature_fingerprint` أو `filtered_headers` أو نقل ملكية الصف (`tenant_id, source_id, integration_id`) أو تعديل `adapter_version` بعد تسجيله الأول بفضل حجب الأعمدة في `GRANT UPDATE` ومشغلي `trg_raw_events_payload_guard` و`trg_jobs_immutable_cols_guard`.
2. **الأثر على `processing_jobs` و`job_attempt_history` وقيود الـ `Lease` و`attempt_token`:**
   - **ما ينكشف في القراءة والإدراج:** يتمكن الاتصال من تنفيذ `SELECT` على جميع الأعمدة الـ 29 لجدول `processing_jobs` (**شاملةً `canonical_event` و`attempt_token` النشط**) و`SELECT` على `job_attempt_history` للمؤسسة `<another_tenant_id>`. وبما أنه يملك `INSERT` مقيداً بسياسة `jobs_worker_parse_insert_rls`، فإذا قرأ أولاً ثلاثية `(tenant_id, source_id, integration_id)` ومعرّف `raw_event_id` صالحين تابعين لـ `<another_tenant_id>`، **يستطيع إدراج مهام `APPLY_EVENT` (`state = 'QUEUED'`) مصطنعة مرتبطة بذلك الحدث الخام** ليقوم `ordura_worker_apply` لاحقاً بمعالجتها.
   - **التفاعل الدقيق لعمليات `UPDATE` مع الـ `Lease` و`attempt_token`:** تمنع سياسة `jobs_worker_parse_update_rls` + السياسة التقييدية `jobs_runtime_update_guard_restrictive_rls` + المشغل `trg_jobs_state_transition_guard` تعديل أي مهمة `APPLY_EVENT` أو أي مهمة في حالات `QUEUED` أو `WAITING_FOR_ORDER` أو الحالات النهائية، لأنها تشترط صرامةً **`job_type = 'PARSE_RAW' AND OLD.state = 'RUNNING' AND OLD.lease_expires_at > clock_timestamp()`** ومطابقة `OLD.attempt_token = ordura.active_attempt_token`. **غير أن التقييم الأمين لحدود الثقة يثبت أنه** إذا صودف وجود مهمة `PARSE_RAW` تابعة لـ `<another_tenant_id>` في حالة `RUNNING` بعقد سارٍ في تلك اللحظة، فإن الاتصال المخترق يستطيع **قراءة `attempt_token` الخاص بها عبر `SELECT`** ثم ضبط `ordura.active_attempt_token` بنفس القيمة وإغلاق تلك المهمة الجارية ومحاولة `job_attempt_history` المفتوحة التابعة لها ضمن الأعمدة الـ 9 / الـ 3 الممنوحة فقط.
   - **ما يبقى محمياً فيزيائياً على الطابور:** يستحيل تنفيذ `DELETE` على الجدولين أو `INSERT` في `job_attempt_history` (`GRANT = NONE`)، ويستحيل تعديل أي من الأعمدة الـ 11 الثابتة (`canonical_event`, `tenant_id`, إلخ) أو أعمدة التتبع الخاصة بـ `APPLY_EVENT` (`order_id`, `mapping_version_used`, `replay_generation`) أو إعادة فتح محاولة مغلقة (`jah_open_only_restrictive_rls`).
3. **الأثر على `integrations` وبقية جداول النظام:**
   - **`integrations`, `integration_credentials`, `branches`, `branch_partner_mappings`, `source_configs`, `source_status_mapping_*`, `users`, وسجلات التدقيق:** جميعها محجوبة كلياً بـ **`GRANT = NONE` (`permission denied`)**؛ فتغيير `current_tenant_id` لا يمنح `ordura_worker_parse` أي قراءة أو كتابة عليها. *(جدول `delivery_partners` مقروء أصلاً على مستوى النظام `System-scoped SELECT` بدون بيانات مستأجرين وبلا صلاحية كتابة)*.
   - **جداول `Order Core` الخمسة ودوال `SECURITY DEFINER` الست (`fn_t2_*`, `fn_filter_existing_order_keys`, `fn_preauth_lookup_credential`):** محجوبة بنسبة 100% بـ **`GRANT = NONE` و`REVOKE EXECUTE`** (`T45`).

##### ج. تحليل أثر تغيير `ordura.current_tenant_id` في اتصال مخترق لدور `ordura_worker_apply`

عند افتراض نفس السيناريو لاتصال مخترق يعمل بدور `ordura_worker_apply` وينفذ `SELECT pg_catalog.set_config('ordura.current_tenant_id', '<another_tenant_id>', true);`، يكون الأثر عبر الجداول وبوابة `T2` كما يلي:

1. **`integrations` والتحقق `AU-5`:**
   - يملك `ordura_worker_apply` صلاحية `SELECT (id, tenant_id, source_id, is_active)` تحت سياسة `integrations_worker_apply_select_rls` (`tenant_id = TENANT_CTX`). لذا يؤدي تغيير `current_tenant_id` إلى تمكينه من **قراءة هذه الأعمدة الأربعة لتكاملات `<another_tenant_id>`**، كما أن استعلام التحقق `AU-5` سينجح إذا مرّر الاتصال معرّف تكامل نشط تابعاً لـ `<another_tenant_id>` يطابق السياق المزور. تبقى أعمدة `(clock_skew_suspected, created_at, updated_at)` وكل عمليات الكتابة (`INSERT/UPDATE/DELETE`) وأسرار `integration_credentials` محجوبة بـ `permission denied`.
2. **`branch_partner_mappings` و`branches`:**
   - تنطبق سياستا `bpm_worker_apply_select_rls` و`branches_worker_apply_select_rls` (`tenant_id = TENANT_CTX`) فيتمكن الاتصال من **قراءة فروع `<another_tenant_id>` وربط متاجرها الخارجية (`external_store_id -> branch_id`)**، بينما تظل عمليات `INSERT / UPDATE / DELETE` محجوبة بالكامل (`GRANT = NONE`).
3. **`source_configs` و`source_status_mapping_versions` و`source_status_mapping_entries`:**
   - هذه الجداول إعدادات منصة عامة على مستوى المصدر مقروءة أصلاً بـ `USING (true)` (`System-scoped` — `MP-3`) ولا تحوي بيانات خاصة بمؤسسة؛ وتظل محمية بالكامل ضد أي `INSERT / UPDATE / DELETE` من العامل (`GRANT = NONE`).
4. **`processing_jobs` (و`job_attempt_history`):**
   - يتمكن الاتصال من **قراءة (`SELECT`) كافة الأعمدة الـ 29 لمهام `<another_tenant_id>` بما فيها `canonical_event` (`JSONB`)** وقراءة `job_attempt_history`. لا يملك العامل صلاحية `INSERT` أو `DELETE` على الجدولين (`GRANT = NONE`)؛ أما `UPDATE` (الأعمدة الـ 11 لـ `APPLY`) فيظل محجوباً عن مهام `PARSE_RAW` والمهام المنتظرة والنهائية، لكنه يصبح ممكناً على مهمة `APPLY_EVENT` تابعة لـ `<another_tenant_id>` إذا كانت في حالة `RUNNING` بعقد سارٍ وقام الاتصال بقراءة `attempt_token` الخاص بها وضبط `ordura.active_attempt_token` به.
5. **`raw_events`:**
   - يتمكن الاتصال من قراءة الأعمدة الـ **8** غير الحساسة فقط (`id, tenant_id, derived_state, ...`) وتحديث الأعمدة الـ **6** الخاصة بتسوية `derive` لصفوف `<another_tenant_id>`؛ بينما **يظل عمود `raw_payload` (`BYTEA`) و`filtered_headers` و`signature_fingerprint` محجوباً فيزيائياً بنسبة 100% (`permission denied` — `D14`)** بفضل `Column-Level GRANT`، وتظل `INSERT / DELETE` ممنوعة (`GRANT = NONE`).
6. **دوال `SECURITY DEFINER` الأربع لبوابة `T2` (`fn_t2_*` المملوكة لـ `ordura_definer_order_core`):**
   - **نتيجة التقييم الأمني الحاسمة لفحص تطابق السياق داخل الدوال:** تتحقق كل دالة في مطلعها من الشرط `NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid = p_tenant_id` وتعمل تحت `FORCE RLS` (`tenant_id = TENANT_CTX`). في التشغيل البرمجي السليم يحرس هذا الفحص ضد أخطاء تمرير المعاملات أو نسيان السياق؛ **ولكن تحت اتصال `ordura_worker_apply` مخترق ينفذ SQL حرّاً، يتحول هذا الشرط إلى فحص اتساق شكلي (`Consistency Check`) لا حاجز تفويض مستقل!** لأن المستدعي نفسه يملك `EXECUTE` على `fn_t2_*` ويستطيع ضبط `ordura.current_tenant_id = '<another_tenant_id>'` وتمرير `p_tenant_id = '<another_tenant_id>'` مطابق له في الاستدعاء نفسه.
   - **ما يترتب على ذلك فعلياً:** يستطيع الاتصال المخترق استدعاء دوال البوابة الأربع على طلبات `<another_tenant_id>` (قراءة مظروف التحكم غير التجاري عبر `fn_t2_get_order_control_envelope`، أو إدراج طلب عبر `fn_t2_insert_new_order` لفرع وتكامل صالحين ضمن تلك المؤسسة، أو أرشفة واستبدال محتوى طلب قائم عبر `fn_t2_archive_and_replace_order_content` بعد قراءة `content_hash` و`current_revision_count` من مظروف التحكم، أو إضافة حدث حالة عبر `fn_t2_record_status_event`)، مقيداً بقيود `Composite FK` و`CHECK` وتتابع `I10` وعدم قابلية حذف أو تعديل سجلات التاريخ والنسخ المؤرشفة (`trg_append_only_immutable`).
   - **ما يظل محمياً فيزيائياً بصرامة (`T45`):** حتى مع استدعاء دوال البوابة، **يظل `ordura_worker_apply` عاجزاً فيزيائياً بنسبة 100% عن تنفيذ `SELECT` مباشر لقراءة أي عمود تجاري في جداول `Order Core` الخمسة** (مثل `total_amount`, `subtotal_amount`, `unit_price`, `line_total`, `item_name`, `options`, `source_extras`) لأن صلاحيته الجدولية والعمودية `NONE` ومخرجات دوال `fn_t2_*` تقتصر على مظروف التحكم غير التجاري فقط دون إرجاع تفاصيل الأصناف أو المبالغ المالية.

##### د. المراجعة الشاملة الكاملة لأثر تزوير `ordura.is_platform_admin = 'true'` (و`current_tenant_id`) في `ordura_app`

عند افتراض حصول مهاجم على تنفيذ SQL عشوائي داخل اتصال `ordura_app` واستدعائه `SELECT pg_catalog.set_config('ordura.is_platform_admin', 'true', true);` (ومعه تغيير `ordura.current_tenant_id` عند الحاجة)، لا تقتصر المراجعة على ما هو محجوب، بل توضح المصفوفة التالية **الأثر الكامل جدولاً بجدول لكل سياسة تعتمد على `IS_SUPER_ADMIN` (`§9.4.1`)** مقابل الحواجز الفيزيائية الدقيقة التي تبقى قائمة:

| الجدول / المجموعة | العمليات التي تصبح متاحة فعلياً عبر المؤسسات/المنصة عند تزوير `IS_SUPER_ADMIN` | الحواجز الفيزيائية الدقيقة التي تبقى صامدة والعمليات التي تمنعها فعلياً (`GRANT / Column ACL / Triggers / Restrictive RLS`) |
| :--- | :--- | :--- |
| **`tenants`** | **قراءة (`SELECT`)** جميع المؤسسات، **إدراج (`INSERT`)** مؤسسات جديدة، و**تعديل (`UPDATE`)** بيانات وحالة نشاط أي مؤسسة (`is_active`, `name`). | **منع `DELETE` و`TRUNCATE`:** صلاحية `GRANT` تقتصر على `SELECT, INSERT, UPDATE` + قيود `ON DELETE RESTRICT` على كافة الجداول الابنة. |
| **`branches`, `branch_partner_mappings`, `menu_items`** | **`SELECT, INSERT, UPDATE` عبر جميع المؤسسات:** قراءة وتعديل فروع وأصناف قوائم وربط متاجر خارجية لأي مؤسسة أو تعطيلها (`is_active = false`). | **منع `DELETE` و`TRUNCATE`** (`GRANT = NONE`)؛ ومنع ربط فرع بتكامل تابع لمؤسسة أخرى بفضل المفاتيح المركبة (`fk_bpm_branch`, `fk_bpm_integration`)؛ ومنع تكرار `(integration_id, external_store_id)` (`uq_bpm_integration_store`). |
| **`users`** | **`SELECT, INSERT, UPDATE` عبر جميع المؤسسات:** قراءة سجلات المستخدمين (شاملةً `hashed_password`)، إنشاء مستخدمين جدد لأي مؤسسة أو بدور `PLATFORM_SUPER_ADMIN`، وتعديل كلمات المرور أو البريد أو التفعيل أو رفع الدور. | **منع `DELETE` و`TRUNCATE`** (`GRANT = NONE`)؛ **منع نقل مستخدم قائم بين المؤسسات (`UPDATE tenant_id`)** ومنع تخفيض مستخدم يحمل `user_permissions` إلى `BRANCH_SUPERVISOR` عبر المشغل **`trg_users_role_permission_guard`**؛ وفرض اقتران الدور بـ `tenant_id` عبر `ck_users_role_tenant_binding`. |
| **`user_branch_assignments` & `user_permissions`** | **`SELECT, INSERT, DELETE` عبر جميع المؤسسات:** قراءة ومنح وسحب إسنادات الفروع والصلاحيات النطاقية (`ingestion.*`) عبر المؤسسات *(وجدول `permissions` المرجعي يظل `SELECT` فقط)*. | **منع `UPDATE` و`TRUNCATE`** (`GRANT = NONE`)؛ ومنع إسناد مستخدم من مؤسسة لفرع في مؤسسة أخرى عبر `fk_user_branch_user` و`fk_user_branch_branch`؛ ومنع منح صلاحية لـ `BRANCH_SUPERVISOR` أو عدم تطابق `tenant_id` عبر **`trg_user_permissions_guard`**؛ ومنع تعديل كتالوج `permissions` (`GRANT SELECT` فقط). |
| **`delivery_partners` & `source_configs`** | **`INSERT, UPDATE` على مستوى المنصة** *(القراءة متاحة أصلاً بـ `USING (true)`)*: إنشاء أو تعديل شركاء التوصيل وإعدادات المصادر (`active_mapping_version`, `freshness_mode`, حدود الانحراف). | **منع `DELETE` و`TRUNCATE`** (`GRANT = NONE`)؛ ومنع توجيه `active_mapping_version` إلى إصدار غير منشور بفضل المفتاح المركب إلى `source_status_mapping_versions`. |
| **`source_status_mapping_versions` & `source_status_mapping_entries`** | **`INSERT` على مستوى المنصة:** نشر إصدارات وقواعد تحويل حالات جديدة (`SELECT` متاح أصلاً بـ `USING (true)`). | **منع `UPDATE` و`DELETE` و`TRUNCATE` على أي إصدار أو مدخل منشور مسبقاً (`MP-4`)** عبر **`GRANT = SELECT, INSERT` فقط** + مشغلي **`trg_append_only_immutable`** و**`trg_prevent_immutable_truncate`**. |
| **`integrations`** | **`SELECT, INSERT` عبر جميع المؤسسات، و`UPDATE` للأعمدة الـ 3 التشغيلية فقط** (`is_active, clock_skew_suspected, updated_at` — مثل تعطيل تكامل مؤسسة أخرى). | **منع `DELETE` و`TRUNCATE`** (`GRANT = NONE`)؛ و**منع تعديل `(id, tenant_id, source_id, created_at)`** عبر حجب الأعمدة في `GRANT UPDATE` ومشغل **`trg_integrations_immutable_cols_guard`**. |
| **`integration_credentials`** | **`SELECT` للأعمدة الـ 11 الوصفية غير السرية عبر جميع المؤسسات**، **`INSERT`** لاعتماد جديد، و**`UPDATE` للأعمدة الـ 5 لدورة الحياة** (`is_active, is_revoked, revoked_at, expires_at, rotated_at` — مثل إبطال مفتاح شريك). | **حجب مطلق (`permission denied`) لقراءة أو تعديل العمودين السريين `encrypted_signing_secret` و`encryption_nonce`** بفضل استبعادهما من `GRANT SELECT` و`GRANT UPDATE` لـ `ordura_app`؛ ومنع تعديل أعمدة الهوية و`kek_version`؛ ومنع `DELETE / TRUNCATE` (`GRANT = NONE`). |
| **`raw_events`** | **`SELECT` لجميع الأعمدة الـ 18 عبر جميع المؤسسات (بما فيها `raw_payload` غير المصفّرة)**، و**`UPDATE` للأعمدة الـ 6 الخاصة بتسوية `derive`** عبر المؤسسات *(ومع تغيير `current_tenant_id` يتاح `INSERT` وفق شكل `T1/T1r`)*. | **منع `DELETE` و`TRUNCATE`** (`GRANT = NONE`)؛ و**منع تعديل أو تصفير `raw_payload` أو `payload_sha256` أو `signature_fingerprint` أو `filtered_headers` أو `adapter_version` أو أعمدة الهوية** بفضل حجب الأعمدة في `GRANT UPDATE` ومشغل **`trg_raw_events_payload_guard`**. |
| **`processing_jobs` & `job_attempt_history`** | **`SELECT` لجميع الأعمدة الـ 29 في `processing_jobs` (شاملاً `canonical_event`) وجميع أعمدة `job_attempt_history` عبر المؤسسات**؛ و**`UPDATE` للأعمدة الـ 8 الخاصة بـ `TM` فقط** على المهام الواقعة في `OLD.state IN ('REJECTED', 'NEEDS_REVIEW')` للتحول إلى `('QUEUED', 'CANCELLED')` *(ومع تغيير `current_tenant_id` يتاح إدراج `PARSE_RAW` في `T1/T1r` فقط)*. | 1) **منع إدراج أي مهمة `APPLY_EVENT`** عبر سياستي `jobs_app_insert_t1_rls / t1r_rls`.<br>2) **منع تعديل أي مهمة في `SUCCEEDED`, `CANCELLED`, `QUEUED`, `RUNNING`, `WAITING_FOR_ORDER`** عبر `jobs_runtime_update_guard_restrictive_rls` + `jobs_app_tm_update_rls` + `trg_jobs_state_transition_guard`.<br>3) **إفشال `COMMIT` لأي تحديث `TM` دون سطر تدقيق مطابق في `ingestion_audit_logs`** عبر القيد المؤجل **`trg_jobs_manual_audit_deferred`**.<br>4) **منع تعديل الأعمدة الـ 11 الثابتة وأعمدة العقد والتتبع الأخرى** عبر `Column-Level GRANT UPDATE` + `trg_jobs_immutable_cols_guard`، ومنع `DELETE` على `processing_jobs` وأي كتابة (`INSERT/UPDATE/DELETE`) على `job_attempt_history`. |
| **`ingestion_audit_logs` & `security_audit_logs`** | **`SELECT` عبر جميع المؤسسات** لكافة سجلات التدقيق الأمني وتدقيق الاستقبال، و**`INSERT`** لسجلات تدقيق جديدة عبر المؤسسات. | **منع `UPDATE` و`DELETE` و`TRUNCATE` لمحو أو تزوير أي سجل تدقيق سابق** عبر **`GRANT = SELECT, INSERT` فقط** + **`trg_security_audit_logs_immutable` / `trg_append_only_immutable`** + **`trg_prevent_immutable_truncate`**؛ واشتراط وجود مستخدم حقيقي مخوّل لـ `actor_user_id` في `trg_ingestion_audit_actor_guard`. |
| **جداول `Order Core` الخمسة (`orders`, `order_items`, `order_status_history`, `order_content_revisions`, `order_content_revision_items`)** | **`SELECT` فقط عبر جميع المؤسسات:** تنكشف قراءة الطلبات وعناصرها وسجل حالاتها ونسخ أرشيفها لجميع المؤسسات لأن سياسات `*_app_select_rls` تتضمن `IS_SUPER_ADMIN`. | **حجب فيزيائي تام (`100% permission denied`) لأي `INSERT` أو `UPDATE` أو `DELETE` أو `TRUNCATE` على الجداول الخمسة** لأن `ordura_app` لا يملك سوى `GRANT SELECT`، ولا يملك `EXECUTE` على دوال `fn_t2_*` أو `fn_filter_existing_order_keys`، ولا يملك عضوية `SET ROLE` في أي مالك دالة أو دور ترحيل (`§9.1`). |
| **`partner_api_credentials` & `alembic_version`** | **لا شيء (`0` وصول).** | محجوبان بالكامل بـ **`GRANT = NONE`** عن `ordura_app` (مع `FORCE RLS` بلا سياسات على `partner_api_credentials`). |

##### هـ. حظر الدالة الوسيطة الساذجة وتقييم خيار الشهادة الموقعة (`Signed Context Assertion` — القرار المفتوح `OD-08`)

1. **لماذا يُحظر حل الدالة الوسيطة الساذجة (`Forbidden Naive SECURITY DEFINER Setter`):** إنشاء دالة `SECURITY DEFINER` تستقبل `(p_tenant_id, p_is_platform_admin)` من `ordura_app` أو من أي دور عامل (`ordura_worker_parse` / `ordura_worker_apply`) وتضبط متغير السياق معتبرةً القيم الممررة دليلاً موثوقاً دون تحقق تشفيري مستقل **محظور أمنياً بالكامل**، لأن الاتصال المخترق سيستدعي تلك الدالة مباشرةً بالقيم المنتحلة نفسها.
2. **تقييم خط الأساس المعتمد (`A13`) مقابل خيار التحقق التشفيري المستقل (`Signed Context Assertion` — موسّع لجميع اتصالات السياق القابل للتغيير في `OD-08`):**

   | معيار التقييم | **الخيار أ (خط الأساس المعتمد حالياً في `A13` و`v0.1.2`):** ضبط `SET LOCAL` في Backend/Workers مع استعلامات معلمية 100% وفصل أدوار صارم | **الخيار ب (`PROPOSED OPTION — OD-08`): شهادة سياق موقعة (`Signed Context Assertion`) يتحقق منها PostgreSQL بمادة تحقق محمية من التعديل أو الاستبدال بواسطة أدوار التشغيل** |
   | :--- | :--- | :--- |
   | **نطاق الأدوار المشمولة** | `ordura_app`, `ordura_worker_parse`, `ordura_worker_apply` تعتمد على كود Python موثوق يضبط `set_config(..., true)` في بداية المعاملة. | يشمل اتصالات التشغيل التي تضبط سياقاً قابلاً للتغيير (`ordura_app`, `ordura_worker_parse`, `ordura_worker_apply` — كلٌّ حسب هويته ودوره). |
   | **آلية العمل** | يتحقق `deps.py` / منسق الـ `Worker` من الهوية أو المهمة ثم يستدعي `set_config(..., true)` محلياً للمعاملة. | يوقّع مصدر موثوق شهادة قصيرة العمر تربط `(tenant_id, subject_id, role_scope, iat/exp, jti/nonce)`، وتتحقق منها دالة حارس معزولة داخل PostgreSQL بمادة تحقق موثوقة لا تستطيع أدوار التشغيل تعديلها أو استبدالها، وتربط السياق المصدق بمعرّف المعاملة الجارية `pg_catalog.pg_current_xact_id()` ومنع إعادة الاستخدام؛ ويظل سر التحقق المتماثل أو المفتاح الخاص للتوقيع غير متاح لأدوار التشغيل وفق الخوارزمية المعتمدة. |
   | **مقاومة استخدام `set_config` لتجاوز التفويض عبر SQL حر في اتصال مخترق** | **غير محصن ضد تنفيذ SQL حر داخل الاتصال نفسه:** يحدّ الأثر فقط سقف `GRANT` والأعمدة والمشغلات الموثق في `§9.4.3.ب–د`. | **لا يتيح استخدام `set_config` تجاوز التفويض** حتى لو نجح الاستدعاء نفسه؛ بشرط أن تستخرج جميع سياسات `RLS` ودوال التفويض السياق حصراً من شهادة تم التحقق منها داخل PostgreSQL، وأن تكون الشهادة مرتبطة بالمعاملة الحالية وغير قابلة لإعادة الاستخدام في معاملة أخرى، وأن تكون مادة التحقق محمية من التعديل أو الاستبدال بواسطة أدوار التشغيل، وأي سر توقيع مستخدم يبقى خارج متناولها. |
   | **المتطلبات والأثر المعماري** | صفر امتدادات إضافية؛ متوافق حرفياً مع `backend/app/core/rls.py` و`Ingestion Pipeline v0.3.1.1 (A13)` و`Backend Architecture v0.1.2`. | يتطلب دراسة معمارية مستقلة (`OD-08`) تغطي ربط المعاملة، ربط المؤسسة والهوية والدور، مدة الصلاحية، منع الإعادة (`Anti-Replay`)، عزل وحماية مفتاح التوقيع (خصوصاً للعمال)، كلفة الأداء لكل معاملة، والتوافق مع `v0.1.2` و`v0.3.1.1`. |

   - **قواعد التفويض الإلزامية عند تطبيق الخيار ب (`Signed Context Assertion` — الفصل بين قيمة المتغير وسياق التفويض الموثوق):**
     - **مصدر التفويض الوحيد:** لا يجوز لسياسات `RLS` أو دوال التفويض الاعتماد مباشرةً على قيمة `tenant_id` أو `is_platform_admin` يمررها الاتصال عبر `Custom GUC` باعتبارها إثباتاً موثوقاً للهوية أو الصلاحية.
     - **واجهة التحقق داخل PostgreSQL:** يجب أن تستخرج سياسات `RLS` ودوال التفويض سياق المؤسسة والهوية والدور والصلاحيات الإدارية من واجهة تحقق موثوقة داخل قاعدة البيانات، تتحقق من الشهادة وتعيد السياق الموثق فقط. لا يجوز أن تعتمد على قيمة `GUC` الخام عند اتخاذ قرار التفويض.
     - **عدم وجود مسار احتياطي غير موثق:** يجب ألا يؤدي غياب الشهادة أو فشل التحقق منها إلى الرجوع إلى `ordura.current_tenant_id` أو `ordura.is_platform_admin` الخام. غياب السياق الموثق أو عدم صلاحيته يعني `Fail-Closed`.
     - **ربط المعاملة:** يجب ربط الشهادة بالمعاملة الحالية باستخدام `pg_catalog.pg_current_xact_id()`، والتحقق من أن الشهادة صالحة لهذه المعاملة تحديداً، ولا يمكن إعادة استخدامها في معاملة أخرى.
     - **ربط هوية العامل والمهمة:** بالنسبة إلى `ordura_worker_parse` و`ordura_worker_apply`، يجب أن يتضمن السياق الموثق هوية الدور والعامل والمهمة (`job_id`) ورمز المحاولة (`attempt_token`) وصلاحية العقد (`lease_expires_at`) عند انطباقها، مع التحقق من مطابقتها للمهمة الفعلية داخل قاعدة البيانات.
     - **سياق مدير المنصة:** بالنسبة إلى `ordura_app`، يجب أن تستند صلاحية `PLATFORM_SUPER_ADMIN` إلى مطالبة موثقة ضمن الشهادة، لا إلى قيمة `ordura.is_platform_admin` الخام.
     - **حماية مادة التحقق:** يجب حماية مفتاح أو مادة التحقق من التعديل أو الاستبدال بواسطة أدوار التشغيل. وإذا استُخدم سر توقيع متماثل، فيجب ألا يكون متاحاً لأدوار التشغيل؛ أما في حالة التوقيع غير المتماثل فتُحدد حماية المفتاح الخاص ومادة التحقق العامة وفق الخوارزمية المعتمدة.
     - **النتيجة عند فشل التحقق:** تعيد عمليات القراءة المقيدة بـ `RLS` صفر صفوف (`0 rows`)، وتُرفض عمليات `INSERT / UPDATE / DELETE` غير المصرح بها، وترفض دوال التفويض أو بوابة `T2` العملية باستثناء تفويض واضح، وفق طبيعة العملية. لا يجوز السماح باستمرار العملية اعتماداً على قيمة سياق غير موثقة.
   - **الخلاصة المعتمدة في `0.1.6-draft`:** التزاماً بعدم تغيير القرارات المعمارية المعتمدة (`A13`, `v0.1.2`, `v0.3.1.1`) دون قرار رسمي، توثق الوثيقة حدود الثقة والآثار الكاملة لتغيير `Custom GUC` في `ordura_app` و`ordura_worker_parse` و`ordura_worker_apply` بشفافية ودقة، وتُبقي المفاضلة مفتوحة في **`OD-08`** (`§12.1`) دون اعتماد تلقائي لأي خيار.
   - **فصل معايير الاختبار بين الخيارين (`POC-04 (5)` — `§12.2`):** يُختبر الخيار أ (`A13`) في المسار **`5-A`** بوصفه **اختبار توصيف لحدود الثقة (`Characterization`)** غايته إثبات السلوك الفعلي وقياس نطاق الانكشاف تحت اتصال مخترق، ولا يُعد نجاحه بأي حال اجتيازاً لاختبار منع التزوير أو إثباتاً لعزل قاعدة البيانات ضد `SQL Injection` أو اتصال مخترق؛ بينما يُختبر الخيار ب (`Signed Context Assertion`) في المسار **`5-B`** بوصفه **اختبار منع فعلي (`Enforcement`)** لا يُعد ناجحاً إلا إذا فشلت جميع محاولات التزوير وإعادة الاستخدام ونجحت العمليات الصحيحة ضمن نطاق الشهادة فقط، ويشمل ذلك للعمال ربط الشهادة بالمهمة (`job_id`) والهوية التشغيلية والعقد (`attempt_token` / `lease_expires_at`) لا بمجرد `tenant_id` يمرره الاتصال. الخيار ب يظل مقترحاً غير منفذ وغير مختبر.

---

### 9.5 التصليد الأمني وبروتوكول إنشاء وملكية دوال `SECURITY DEFINER` وتصميم واجهة `T45` (`PROPOSED — Pending PoC`)

#### أ. المقارنة والإجراء التنفيذي الصحيح لإنشاء دوال `SECURITY DEFINER` بملكية معزولة في `PostgreSQL 18`

> [!IMPORTANT]
> **المفاضلة الهندسية في `PostgreSQL 18` بين الإنشاء المباشر تحت `SET LOCAL ROLE` وبين `CREATE + ALTER FUNCTION ... OWNER TO`:**
>
> | المعيار في `PostgreSQL 18` | **الأسلوب المختار (الأسلوب أ): الإنشاء المباشر تحت `SET LOCAL ROLE <definer_role>` بعد منح `CREATE` مؤقت من مالك المخطط `ordura_migrator`** | **الأسلوب البديل (الأسلوب ب): الإنشاء باسم `ordura_migrator` ثم تنفيذ `ALTER FUNCTION ... OWNER TO <definer_role>`** |
> | :--- | :--- | :--- |
> | **الشرط القانوني لمنح وسحب `CREATE ON SCHEMA public`** | متحقق 100% لأن `ordura_migrator` هو **مالك المخطط `public`** (`ALTER SCHEMA public OWNER TO ordura_migrator` في `§9.2 أولاً`) دون الحاجة لأي `WITH GRANT OPTION` مفوضة. | يتطلب نفس الشرط بالضبط لأن `ALTER FUNCTION ... OWNER TO` يشترط في PostgreSQL امتلاك المالك الجديد صلاحية `CREATE` على المخطط لحظة النقل! |
> | **انعدام اللحظة الوسيطة للملكية و`PUBLIC EXECUTE`** | **أعلى أماناً وأبسط:** تولد الدالة منذ اللحظة الأولى مملوكةً مباشرةً لـ `<definer_role>` وخاضعةً لقواعد `ALTER DEFAULT PRIVILEGES FOR ROLE <definer_role>` (صفر `PUBLIC EXECUTE`). | تمر الدالة بلحظة وسيطة داخل المعاملة مملوكةً لـ `ordura_migrator` ثم يُعاد نسخ مانح `proacl` عند `OWNER TO`. |
> | **التوافق مع التحديثات المستقبلية (`CREATE OR REPLACE FUNCTION`) مع `INHERIT FALSE`** | **يعمل دائماً بنجاح:** لأن `SET LOCAL ROLE <definer_role>` يجعل المنفذ هو المالك الحالي للدالة عند استبدالها في أي ترحيل لاحق. | **يفشل في الترحيلات اللاحقة!** لأن `ordura_migrator` يحمل `WITH INHERIT FALSE`، فيرفض PostgreSQL تنفيذ `CREATE OR REPLACE` على دالة يملكها `<definer_role>` ما لم يتحول إليه بـ `SET ROLE` أولاً! |

**البروتوكول الذري المختار والقابل للتنفيذ فعلياً بواسطة `ordura_migrator` داخل معاملة ترحيل واحدة (`BEGIN ... COMMIT`):**

1. **المتطلبات المسبقة المتحققة من `§9.2`:** (أ) `ordura_migrator` هو مالك المخطط `public` (بعد إتمام نقل الملكية في التأسيس وسحب صلاحية `CREATE ON DATABASE <target_database>` المؤقتة عنه؛ إذ يكفي امتلاكه لـ `SCHEMA public` لإنشاء الكائنات داخل `public` وتفويض `CREATE ON SCHEMA public` مؤقتاً دون أي صلاحية إنشاء مخططات على مستوى قاعدة البيانات)، (ب) `ordura_migrator` يملك عضوية `WITH INHERIT FALSE, SET TRUE, ADMIN FALSE` في ملاك الدوال الثلاثة (`NOLOGIN NOSUPERUSER NOBYPASSRLS NOINHERIT`)، و(ج) سُحب `EXECUTE ON FUNCTIONS FROM PUBLIC` عالمياً وفي `public` لملاك الدوال الثلاثة مسبقاً.
2. **الخطوة 1 — منح مؤقت ومحلي لمعاملة الترحيل لصلاحية `CREATE ON SCHEMA public` لمالك الدالة المستهدف فقط (بصفتنا مالك المخطط `public`):**
   ```sql
   BEGIN;

   -- ينجح قانونياً في PostgreSQL 18 لأن ordura_migrator هو مالك المخطط public (لا يراه أي اتصال خارجي قبل COMMIT):
   GRANT CREATE ON SCHEMA public TO ordura_definer_order_core;
   ```
3. **الخطوة 2 — التحول المحلي إلى مالك الدالة غير التفاعلي وإنشاء الدالة مباشرةً بملكيته وبـ `search_path` مصقول (`pg_temp` أخيراً) وضبط `ACL` الدالة:**
   - يُحظر إغفال `pg_temp` في `SET search_path` لأن PostgreSQL يضعه **أولاً بشكل ضمني** عند عدم ذكره، مما يفتح ثغرة اختطاف الكائنات المؤقتة (`Temporary Schema Hijacking`).
   ```sql
   SET LOCAL ROLE ordura_definer_order_core;

   CREATE OR REPLACE FUNCTION public.fn_t2_insert_new_order(...)
   RETURNS ...
   LANGUAGE plpgsql
   SECURITY DEFINER
   SET search_path = pg_catalog, public, pg_temp
   AS $$
   BEGIN
       -- كافة المراجع داخل جسم الدالة مؤهلة بالمخطط صراحةً: public.orders, pg_catalog.clock_timestamp(), إلخ.
       ...
   END;
   $$;

   -- تثبيت سحب PUBLIC ومنح الاستدعاء الانتقائي باسم المالك الفعلي للدالة مباشرةً:
   REVOKE ALL ON FUNCTION public.fn_t2_insert_new_order(...) FROM PUBLIC;
   GRANT EXECUTE ON FUNCTION public.fn_t2_insert_new_order(...) TO ordura_worker_apply;

   RESET ROLE;
   ```
4. **الخطوة 3 — السحب الفوري لصلاحية `CREATE ON SCHEMA public` من مالك الدالة قبل `COMMIT` في المعاملة نفسها:**
   ```sql
   -- سحب صلاحية CREATE قبل انتهاء المعاملة؛ استدعاء الدالة لاحقاً لا يتطلب سوى USAGE ON SCHEMA public!
   REVOKE CREATE ON SCHEMA public FROM ordura_definer_order_core;

   COMMIT;
   ```
5. **الضمانات السبعة المتحققة بعد `COMMIT` (تُختبر عملياً في `POC-04`):**
   - بقاء ملاك الدوال الثلاثة `NOLOGIN NOSUPERUSER NOBYPASSRLS NOINHERIT` ومفصولين تماماً عن بعضهم وعن أدوار التشغيل.
   - عدم بقاء أي صلاحية `CREATE` دائمة لملاك الدوال أو أدوار التشغيل على `public`، وعدم وجود أي `WITH GRANT OPTION` معلقة.
   - انعدام أي نافذة `PUBLIC EXECUTE` منذ لحظة الإنشاء الذري، وبقاء `pg_temp` في آخر `search_path`.

#### ب. الخيار الأول المدروس لتحقيق `T45` (`PROPOSED — Pending PoC`): بوابة بيانات رقيقة دون تكرار منطق المجال
- تبقى جميع قواعد العمل لـ `Canonical Order Model v1.1/v1.2` **في بايثون (`order_management_service.py`) بنسبة 100%**.
- تتحقق كل دالة من الدوال الأربع المملوكة لـ `ordura_definer_order_core` في سطرها الأول من أن `NULLIF(pg_catalog.current_setting('ordura.current_tenant_id', true), '')::uuid = p_tenant_id` (وإلا ترفع استثناءً أمنياً) *(ملاحظة حدود الثقة الأمنية — انظر `§9.4.3.ج`: يحرس هذا الفحص ضد أخطاء تمرير المعاملات أو نسيان السياق في كود العامل السليم، لكنه يصبح فحص اتساق شكلياً إذا تعرض اتصال `ordura_worker_apply` نفسه لتنفيذ SQL حر فغيّر `ordura.current_tenant_id` ومرّر `p_tenant_id` مطابقاً له؛ ومع ذلك يظل `SELECT` المباشر على الأعمدة التجارية لجداول `Order Core` الخمسة محجوباً فيزيائياً بنسبة 100% لأن صلاحية العامل الجدولية `NONE` ومخرجات الدوال تقتصر على مظروف التحكم غير التجاري)*:
  1. `fn_t2_get_order_control_envelope(...)`: تقفل صف `public.orders` بـ `FOR UPDATE` (`L2`) وتعيد حقول التحكم غير التجارية فقط شاملةً `current_revision_count`.
  2. `fn_t2_insert_new_order(...)`: تدرج الطلب وعناصره وأول حالة (`ON CONFLICT DO NOTHING` — `IDM-1`) وتعيد `(inserted BOOLEAN, order_id UUID)`.
  3. `fn_t2_archive_and_replace_order_content(...)`: تتحقق تحت قفل `orders FOR UPDATE` من تطابق `content_hash` (`IDM-3`) ومن `COALESCE(MAX(revision_no), 0) = p_expected_revision_count`، وتحسب `v_next_revision_no := p_expected_revision_count + 1` (`I10`)، وتنسخ البيانات السابقة داخلياً في PostgreSQL إلى `order_content_revisions` و`order_content_revision_items` دون إخراج الأعمدة التجارية إلى العامل، ثم تحدّث `orders` وتستبدل `order_items`.
  4. `fn_t2_record_status_event(...)`: تدرج صف `order_status_history` (`ON CONFLICT DO NOTHING` — `IDM-2`) وتحدّث ملخص الحالة على `orders` عند `applied = true` أو `status_conflict = true`.

#### ج. جدول المقارنة المعمارية والأمنية والتنفيذية لخيارات تحقيق `T45`

| معيار المقارنة | **الخيار 1 (`PROPOSED — Pending PoC`):** دوال بوابة بيانات رقيقة `SECURITY DEFINER` لمالك `NOBYPASSRLS` + منطق الأعمال في بايثون | **الخيار 2:** إجراء `PL/pgSQL SECURITY DEFINER` ضخم ينفذ منطق `Order Core` كاملاً داخل قاعدة البيانات | **الخيار 3:** صلاحيات أعمدة في PostgreSQL (`Column-Level SELECT` + `Table INSERT/UPDATE`) بلا دوال | **الخيار 4:** تبديل دور محلي مؤقت (`SET LOCAL ROLE ordura_order_writer`) داخل المعاملة |
| :--- | :--- | :--- | :--- | :--- |
| **حجب `SELECT` المباشر على الأعمدة التجارية عن `ordura_worker_apply` (`T45`)** | **متحقق نظرياً (يُثبت بـ `POC-01`):** `0` صلاحيات جدولية أو عمودية؛ أي `SELECT` مباشر يفشل بـ `permission denied`. | **متحقق:** لا صلاحيات جدولية للعامل. | **فاشل:** نسخ العناصر القديمة إلى `order_content_revision_items` من بايثون يستلزم منح `SELECT` على أعمدة `order_items` التجارية، مما يكسر `T45`. | **فاشل على حدود DB:** عضوية الدور الكاتب تمكّن الجلسة من تفعيل الدور وقراءة كافة الأعمدة التجارية. |
| **فصل `Releaser` العابر للمؤسسات عن `T2`** | **متحقق:** مالك مستقل `ordura_definer_releaser` بصلاحية عمودية على 4 أعمدة مفتاح فقط. | يتطلب فصل دور ثانٍ كذلك. | يتطلب دالة أو عرضاً منفصلاً للـ `Releaser`. | غير معزول. |
| **بقاء `FORCE RLS` وعدم وجود `BYPASSRLS`** | **متحقق:** المالك `ordura_definer_order_core` يحمل `NOBYPASSRLS` ومقيد بسياسات `FORCE RLS` على `current_tenant_id`. | **متحقق** بالشرط نفسه. | **متحقق** مباشرةً. | **متحقق** أفقياً فقط. |
| **عدم تكرار منطق المجال بين Python وSQL** | **متحقق 100%:** قواعد `v1.1/v1.2` تبقى في بايثون؛ الدوال تنفذ وصول بيانات ذرياً فقط. | **مرفوض:** يكرر آلة الحالات وبصمة المحتوى والحداثة في `PL/pgSQL`. | **متحقق.** | **متحقق.** |
| **مخاطر `search_path` ونقل الملكية ونافذة الإنشاء** | معالَجة بـ `search_path = pg_catalog, public, pg_temp` وبروتوكول نقل الملكية الذري مع سحب `CREATE` قبل `COMMIT` وحجب `PUBLIC EXECUTE` (يُثبت بـ `POC-04`). | سطح كود SQL أكبر داخل `SECURITY DEFINER`. | لا يستخدم `SECURITY DEFINER` لكنه يكشف صلاحيات كتابة مفتوحة. | سطح تصعيد كامل. |

---

## 10. Retention, Purger & Replay Constraints

تترجم البنية الفيزيائية سياسة الاحتفاظ والتنظيف والـ `Replay` المعتمدة في `Ingestion Pipeline v0.3.1.1 (§4.2, §8, §13, D4, D14, D17)`:

| العنصر الفيزيائي | مدة الاحتفاظ | شرط الأهلية الفيزيائي لعمل `Purger` | الأثر الفيزيائي في الجداول | الأثر على `Replay` |
| :--- | :--- | :--- | :--- | :--- |
| **بايتات الحمولة الخام (`raw_events.raw_payload`)** | **90 يوماً** من `raw_events.received_at` | `received_at < clock_timestamp() - interval '90 days'` **و** عدم وجود أي مهمة لنفس `raw_event_id` بحالة `IN ('QUEUED', 'RUNNING', 'WAITING_FOR_ORDER', 'NEEDS_REVIEW')` (تحت قفل `L3 SKIP LOCKED` ثم `L4` — `RT-1`, `RT-5`). | `UPDATE raw_events SET raw_payload = NULL, payload_purged_at = clock_timestamp()`؛ يبقى صف `raw_events` وجميع مهام `processing_jobs` وحقل `canonical_event` كما هي. | **لا يمنع `Replay`** لمهام `APPLY_EVENT`؛ يرفض فقط عرض الحمولة (`PAYLOAD_PURGED`) ويمنع إعادة تحليل البايتات الخام (`D14`). |
| **جسم `processing_jobs.canonical_event` في `APPLY_EVENT`** | **سنة كاملة** من `processing_jobs.terminal_at` (وطوال بقاء `NEEDS_REVIEW`) | لا يُصفَّر أبداً طوال وجود صف المهمة بفضل القيد الفيزيائي `ck_jobs_canonical_event_presence`. | يبقى `IS NOT NULL` طوال عمر المهمة، ويُحذف مع صف المهمة عند حذف الوحدة بعد سنة. | هو الشرط الوحيد لتوفر بيانات `Replay` لمهمة `APPLY_EVENT` في `REJECTED` أو `NEEDS_REVIEW` (`RT-2`). |
| **الوحدة الكاملة (`job_attempt_history` + `processing_jobs` + `raw_events`)** | **سنة كاملة** من أحدث `terminal_at` لمهام الوحدة | كل مهام الوحدة في `('SUCCEEDED', 'REJECTED', 'CANCELLED')` **و** `max(terminal_at) < clock_timestamp() - interval '1 year'` (`ck_jobs_terminal_at_coupling`، مع استثناء `NEEDS_REVIEW` — `RT-5`). | حذف بالترتيب الصارم من الأبناء للآباء (`RT-4`):<br>1) `DELETE FROM job_attempt_history`<br>2) `DELETE FROM processing_jobs`<br>3) `DELETE FROM raw_events` | تنتهي إمكانية `Replay` لتلك المهمة نهائياً بحذفها. |
| **سجل تدقيق المراجعة (`ingestion_audit_logs`)** | دائم في هذه المرحلة (`D12`, `§13.1`) | لا يمسه `Purger`. | يبقى سليماً لعدم وجود `FK` إلى `processing_jobs` أو `raw_events`. | سجل مرجعي دائم للإجراءات اليدوية السابقة. |
| **كيانات الطلب (`orders`, `order_items`, `order_status_history`, `order_content_revisions`, `order_content_revision_items`)** | **دائمة (`Permanent`)** | ملك `Order Core` ولا تخضع لـ `Purger` مطلقاً (`RT-3`). | تبقى مقروءة وسليمة 100% بعد حذف وحدات `Ingestion` بفضل غياب `FK` على `raw_event_id` و`job_id` (`D17`, `RT-4`, `T41`). | منع التكرار الدائم (`IDM-1..3`) يظل فاعلاً حتى بعد سنة. |

---

## 11. Migration from Phase 1 to Phase 2

> [!WARNING]
> **قاعدة عدم افتراض خلو قاعدة البيانات (`Non-Empty DB Assumption`):**  
> لم يتم التحقق من خلو قاعدة البيانات الحية في الفحص السابق؛ لذا يُحظر افتراض وجود `0 صفوف`، ويُنفذ الانتقال من الترحيل `001` (`314d8a6057e6`) وفق منهجية آمنة سداسية الخطوات: **`Verify -> Bootstrap Prerequisite -> Expand -> Backfill -> Validate -> Contract`** بموافقة صريحة من المطور قبل كل خطوة.

### 11.1 المرحلة 0: بوابة الفحص الحي والمتطلبات الإدارية التمهيدية (`Verify Gate & DBA Bootstrap Prerequisite`)
1. **الفحص الحي للقراءة فقط (`Verify Gate`):**
   - فحص أعداد الصفوف الفعلية في الجداول الثمانية القائمة، وحصر جميع أزواج `(tenant_id, delivery_partner_id)` الموجودة فعلياً في `branch_partner_mappings`، وأي صفوف قائمة في `partner_api_credentials`.
   - فحص مالك المخطط `public` في `pg_namespace` ومالكي الجداول والدوال في `pg_tables` و`pg_proc` وقواعد `pg_default_acl` (`defaclrole`, `defaclnamespace`, `defaclacl`) لتسمية كل دور منشئ سابق بدقة في جمل `ALTER DEFAULT PRIVILEGES FOR ROLE`.
   - التحقق من عدم وجود تعارضات بيانات قائمة تمنع الترقية (مثل وجود مستخدم بدور `BRANCH_SUPERVISOR` مخالف، أو قيم فارغة في `external_store_id`).
2. **خطوة التأسيس الإدارية لمرة واحدة (`DBA / postgres Bootstrap Prerequisite — §9.2 أولاً`):**
   - ينفذها حساب التأسيس الإداري (`postgres` / DBA أو الجهة الإدارية المخولة فعلياً على `<target_database>`) خارج `Alembic` قبل تشغيل الترحيلات بدور `ordura_migrator`: إنشاء الأدوار الثمانية غير الفائقة، ومنح `ordura_migrator` وحده عضوية `WITH INHERIT FALSE, SET TRUE, ADMIN FALSE` على ملاك الدوال الثلاثة (دون أي عضوية بين أدوار التشغيل وملاك الدوال)، وإلغاء قواعد `ALTER DEFAULT PRIVILEGES FOR ROLE postgres` العالمية والمخططية، وفك `REVOKE ordura_app FROM postgres`، وتنفيذ التسلسل القابل للتنفيذ رسمياً في `PostgreSQL 18` (`sql-alterschema.html`) لنقل ملكية المخطط `public` دون إبقاء صلاحيات زائدة على قاعدة البيانات:
     ```sql
     -- Executed by postgres / DBA during bootstrap only.

     GRANT CREATE ON DATABASE <target_database>
     TO ordura_migrator;

     ALTER SCHEMA public
     OWNER TO ordura_migrator;

     REVOKE CREATE ON DATABASE <target_database>
     FROM ordura_migrator;
     ```
   - يلي ذلك نقل ملكية كائنات المرحلة الأولى داخل `public` إلى `ordura_migrator`، وقصر `CREATE ON SCHEMA public` على مالكه `ordura_migrator` فقط (مع بقاء `USAGE` فقط للأدوار السبعة الأخرى ودون أي `WITH GRANT OPTION` معلقة)؛ وبفضل ملكيته لـ `SCHEMA public` يحتفظ `ordura_migrator` بكامل قدرته على إنشاء الكائنات داخل `public` رغم سحب `CREATE ON DATABASE <target_database>`.
   - **مسار التأسيس المدعوم ونطاقه (`§9.2 أولاً — المساران A وB`):** التسلسل أعلاه هو **المسار A (`SUPERUSER`)** وهو المسار الوحيد المدعوم عملياً في هذا المشروع دون أي عضوية مؤقتة إضافية. أما **المسار B (`Non-Superuser`)** فموثق في `§9.2 (3-B)` كبديل مشروط يقتصر على خطوة نقل ملكية `public` (عضوية مؤقتة `GRANT ordura_migrator TO <bootstrap_schema_owner> WITH INHERIT FALSE, SET TRUE, ADMIN FALSE` يمنحها `SUPERUSER` أو حامل `ADMIN OPTION` على `ordura_migrator`، ثم سحبها مع `CREATE ON DATABASE` فور النقل)، ولا يُعتمد إلا بعد اجتياز `POC-04 (1-B)` وموافقة صريحة من المطور.

### 11.2 خطة الترحيل الحتمية والآمنة لوجود بيانات فعلية (`Expand → Deterministic Backfill → Validate → Contract` — المنفّذ: `ordura_migrator`)

> [!NOTE]
> **تصحيح وتثبيت عدّ الجداول النطاقية الجديدة في المرحلة الثانية (`17` جدولاً جديداً وليس `16`):**  
> ورد في نص البند `11.2` من المسودة `0.1.1-draft` لفظ «الجداول الستة عشر الجديدة» نتيجة خطأ جمع لفظي (`4 + 7 + 5 = 16` بإغفال `menu_items` من المجموع الرقمي رغم ذكر اسمه صراحةً داخل القوسين)، في حين أن العدّ الفعلي بالأسماء (باستثناء جداول المرحلة الأولى الثمانية القائمة — ومنها `branch_partner_mappings` الذي يُحدَّث في موقعه — وباستثناء الجدول التقني `alembic_version`) هو **`17` جدولاً نطاقياً جديداً كلياً** (`5` في `IAM & Catalog` + `7` في `Ingestion` + `5` في `Order Core` = `17`، ليصبح إجمالي الجداول النطاقية النشطة `7 + 17 = 24` جدولاً كما في `§3.1` و`§4` و`§5` و`§9`).

1. **المرحلة 1 — `Expand` (توسيع غير كاسر وتطهير الصلاحيات وبذر `permissions`):**
   - تنفيذ بروتوكول تطهير الصلاحيات في `§9.2 ثانياً` (`ALTER DEFAULT PRIVILEGES FOR ROLE ordura_migrator / ordura_definer_*` عالمياً وفي `public`، ثم `Blanket Clean-Slate REVOKE`).
   - **تجميد وعزل `partner_api_credentials` دون حذفه (`No DROP TABLE`):** تفعيل `ENABLE + FORCE ROW LEVEL SECURITY` عليه بدون أي سياسة (`Default-Deny`) وإبقاؤه بصلاحية `NONE` لكافة أدوار التشغيل وملاك الدوال.
   - **إنشاء الجداول السبعة عشر الجديدة كلياً (مرتبة بالاسم والعدد):**
     1. `permissions` — **ويبذر `ordura_migrator` صفوف الصلاحيات الثلاثة الثابتة (`ingestion.replay`, `ingestion.resolve_review`, `ingestion.view_payload`) فور إنشائه وقبل تفعيل `ENABLE + FORCE ROW LEVEL SECURITY` في الأسطر التالية داخل معاملة `Expand` نفسها** *(لذلك لا يحتاج `permissions` إلى أي سياسة `Backfill` مؤقتة)*.
     2. `user_permissions`
     3. `integrations`
     4. `integration_credentials`
     5. `menu_items`
     6. `source_status_mapping_versions`
     7. `source_status_mapping_entries`
     8. `source_configs`
     9. `raw_events`
     10. `processing_jobs`
     11. `job_attempt_history`
     12. `ingestion_audit_logs`
     13. `orders`
     14. `order_items`
     15. `order_status_history`
     16. `order_content_revisions`
     17. `order_content_revision_items`
   - إنشاء دوال الواجهات الست (`SECURITY DEFINER`) مباشرةً بملكية ملاكها غير التفاعليين عبر `SET LOCAL ROLE` بعد المنح المؤقت لـ `CREATE ON SCHEMA public` من مالك المخطط `ordura_migrator` ثم السحب الفوري لـ `CREATE` قبل `COMMIT` وفق بروتوكول `§9.5.أ`، وإنشاء المشغلات (`§7.4`) وتفعيل `ENABLE + FORCE RLS` وسياسات `§9.4.1` وصلاحيات الجداول والأعمدة (`§9.3`).
   - **توسيع `branch_partner_mappings` بأمان عند وجود صفوف فعلية:**
     - إضافة العمود **`integration_id UUID NULL`** (يقبل `NULL` مؤقتاً حتى لا يفشل `ALTER TABLE` على الصفوف الموجودة).
     - إضافة المفتاح المركب `fk_bpm_integration` (`FOREIGN KEY (tenant_id, integration_id) REFERENCES integrations(tenant_id, id) MATCH SIMPLE ON DELETE RESTRICT NOT VALID`) وفهرس المساعدة، مع الإبقاء المؤقت على `delivery_partner_id` كمصدر لعملية الملء.
     - إنشاء جدول تعيين صريح اختياري خاص بالترحيل فقط (مملوك لـ `ordura_migrator` ويُسقط في `Contract`، دون مساس بنموذج المجال أو حسم `OD-04`):
       `migration_bpm_integration_overrides (bpm_id UUID PRIMARY KEY REFERENCES public.branch_partner_mappings(id), tenant_id UUID NOT NULL, target_integration_id UUID NOT NULL, FOREIGN KEY (tenant_id, target_integration_id) REFERENCES public.integrations(tenant_id, id))`
       لاستخدامه حصراً إذا وُجد أكثر من سجل `Integration` لنفس `(tenant_id, source_id)`.
2. **المرحلة 2 — `Backfill` الحتمي على مستوى الزوج المتميز `DISTINCT (tenant_id, source_id)` (ملء البيانات تحت `FORCE RLS` بدور `ordura_migrator` حصراً دون تكرار أو اختيار عشوائي):**
   - إنشاء السياستين المؤقتتين `integrations_migrator_backfill_rls` (على `public.integrations`) و`bpm_migrator_backfill_rls` (على `public.branch_partner_mappings`) مقيدتين حصراً بـ **`FOR ALL TO ordura_migrator`** وبشرط `USING` و`WITH CHECK`:
     `pg_catalog.current_setting('ordura.migration_backfill_active', true) = 'true'`.
   - **آلية التنسيق داخل معاملة `Backfill` لمنع إنشاء `Integration` مكرر دون فرض قيد `UNIQUE (tenant_id, source_id)` دائم:** في مطلع معاملة `Backfill` (بعد `SET LOCAL ordura.migration_backfill_active = 'true'`), يأخذ `ordura_migrator` قفل تنسيق معاملي صريح `LOCK TABLE public.integrations, public.branch_partner_mappings IN SHARE ROW EXCLUSIVE MODE;` يمنع أي كتابة متزامنة على الجدولين طوال معاملة الملء دون الحاجة لإضافة قيد `UNIQUE (tenant_id, source_id)` دائم (إذ يظل تعدد التكاملات لنفس المصدر قراراً مفتوحاً في `OD-04`).
   - **وحدة المعالجة الحتمية (مستوى الزوج المتميز لا الصف المنفرد):** يعمل `Backfill` على مجموعات الأزواج المتميزة **`DISTINCT (tenant_id, source_id)`** المستخرجة عبر `GROUP BY bpm.tenant_id, bpm.delivery_partner_id` من سجلات `branch_partner_mappings WHERE integration_id IS NULL` (حيث `source_id = branch_partner_mappings.delivery_partner_id`)، ويحسب لكل زوج متميز عدد صفوف `public.integrations` القائمة المطابقة لنفس `(tenant_id, source_id)` (`match_count`)، ثم يطبق القواعد الحتمية الثلاث التالية مع شرط التطابق الصارم للمؤسسة والمصدر لمنع ربط صفوف من مؤسسات مختلفة بالتكامل نفسه:

     | عدد التكاملات المطابقة للزوج المتميز (`match_count`) | السلوك الحتمي الإلزامي على مستوى الزوج `DISTINCT (tenant_id, source_id)` في `Stage 2 (Backfill)` |
     | :---: | :--- |
     | **`0`** | 1) تُجمَّع كافة سجلات `branch_partner_mappings` التي تشترك في الزوج نفسه `(tenant_id, source_id = delivery_partner_id)` في مجموعة واحدة (`GROUP BY tenant_id, delivery_partner_id`).<br>2) تُحسب حالة النشاط المجمعة على مستوى الزوج كاملاً باستخدام **`bool_or(bpm.is_active)`** عبر جميع فروع ذلك الزوج (تكون `true` إذا كان فرع واحد على الأقل نشطاً، و`false` إذا كانت جميع فروع الزوج غير نشطة).<br>3) يُنشأ **سجل `Integration` واحد فقط** لذلك الزوج المتميز *(يُحظر قطعياً إنشاء `Integration` منفصل لكل صف فرع!)*.<br>4) تُربط **جميع** سجلات `branch_partner_mappings` التابعة لذلك الزوج نفسه (`WHERE bpm.tenant_id = pair.tenant_id AND bpm.delivery_partner_id = pair.source_id AND bpm.integration_id IS NULL`) بمعرّف `integration_id` الوحيد الذي أُنشئ للتو. |
     | **`1`** | يُستخدم سجل `Integration` الوحيد المطابق للزوج `(tenant_id, source_id)`، وتُربط به **جميع** سجلات الفروع التابعة لذلك الزوج نفسه (`WHERE integration_id IS NULL`) بصورة حتمية لا تحتمل اللبس. |
     | **`> 1`** *(تعدد تكاملات قائمة لنفس المؤسسة والمصدر)* | **يُحظر منعاً باتاً اختيار أول صف، أو استخدام `LIMIT 1`، أو `MIN(id)`، أو أي ترتيب اصطناعي للاختيار!** يفحص الترحيل جدول التعيين الصريح `migration_bpm_integration_overrides` لكل سجل فرع `bpm.id` ضمن هذا الزوج مع التحقق الفيزيائي من تطابق `integrations.tenant_id = bpm.tenant_id AND integrations.source_id = bpm.delivery_partner_id`:<br>• إن وُجد تعيين صريح صالح ومطابق للمؤسسة والمصدر -> يُربط `bpm.integration_id = target_integration_id`.<br>• إن لم يوجد تعيين صريح أو كان غير مطابق -> **يبقى `integration_id IS NULL`** وتوقف بوابة `Validate` الترحيل فوراً قبل أي تضييق أو حذف. |

   - **مثال توضيحي لحتمية التجميع عند تعدد الفروع لنفس الزوج (`match_count = 0`):** لنفترض أن المؤسسة `T1` لديها **3 فروع** مسجلة مع شريك التوصيل `S1` في `branch_partner_mappings`: الفرع `B1` (`is_active = false`)، والفرع `B2` (`is_active = true`)، والفرع `B3` (`is_active = false`)، ولا يوجد أي صف سابق لـ `(T1, S1)` في `integrations` (`match_count = 0`). يجمع `Backfill` الصفوف الثلاثة تحت الزوج المتميز الواحد `(T1, S1)`، ويحسب `bool_or(false, true, false) = true`، وينشئ **صفاً واحداً فقط** في `integrations` (`id = I1, tenant_id = T1, source_id = S1, is_active = true`)، ثم يحدّث صفوف الفروع الثلاثة (`B1`, `B2`, `B3`) جميعاً لتشير إلى `integration_id = I1` نفسه.
   - **انتقال الاعتمادات من `partner_api_credentials`:** بما أن `hashed_secret` القديم تجزئة أحادية الاتجاه لا تصلح رياضياً للتحقق من `HMAC` على `raw_bytes` (`B-1`)، لا يُنسخ `hashed_secret` إلى `integration_credentials`؛ بل يُصدر الترحيل تقريراً تشغيلياً بأي مفاتيح نشطة كانت مسجلة في `partner_api_credentials` ليُنشئ مدير المنصة/المؤسسة أسرار توقيع جديدة مشفرة بـ `AES-256-GCM` لكل `Integration` قبل تفعيل استقبال الـ Webhooks.
3. **المرحلة 3 — `Validate` (بوابة الإيقاف الإلزامية قبل التضييق تحت `SET LOCAL ordura.migration_backfill_active = 'true'`):**
   - **بوابة كشف الغموض وعدم الاكتمال:** فحص وإثبات أن `SELECT COUNT(*) FROM public.branch_partner_mappings WHERE integration_id IS NULL` يساوي **`0`**؛ فإذا بقي صف واحد غير معيّن (بما في ذلك أي حالة `match_count > 1` بدون تعيين صريح في `migration_bpm_integration_overrides`)، **تُجهَض خطوة `Validate` فوراً بـ `RAISE EXCEPTION` مفصّل قبل فرض `SET NOT NULL` أو إسقاط العمود القديم `delivery_partner_id`**.
   - فحص وإثبات تطابق المؤسسة والمصدر لكل صف: عدم وجود أي صف في `branch_partner_mappings` يختلف فيه `(tenant_id, delivery_partner_id)` عن `(integrations.tenant_id, integrations.source_id)`.
   - فحص عدم وجود أي تكرار على `(integration_id, external_store_id)` ثم تنفيذ `ALTER TABLE public.branch_partner_mappings VALIDATE CONSTRAINT fk_bpm_integration`.
4. **المرحلة 4 — `Contract` (فرض القيود النهائية وحذف سياسات وجدول الترحيل المؤقت):**
   - فرض عدم الفراغ: `ALTER TABLE public.branch_partner_mappings ALTER COLUMN integration_id SET NOT NULL`.
   - إنشاء القيد `uq_bpm_integration_store UNIQUE (integration_id, external_store_id)` والقيد `ck_bpm_ext_store_nonempty`.
   - إسقاط جدول التعيين المؤقت `DROP TABLE IF EXISTS public.migration_bpm_integration_overrides`، وحذف الفهرس القديم المانع لتعدد الفروع `uq_branch_partner_active_tenant`، وحذف القيود المرتبطة بالعمود القديم `delivery_partner_id` ثم إسقاط عمود `delivery_partner_id` المكرر من `branch_partner_mappings` *(وتتضمن دالة `downgrade()` العكسية إعادة إنشاء `delivery_partner_id` وتعبئته حتمياً من `integrations.source_id` عبر `integration_id` قبل وضع `NOT NULL`)*.
   - تحديث سياسة `bpm_tenant_isolation_policy` لإزالة شرط `ordura.current_partner_id` وإضافة سياسة القراءة `bpm_worker_apply_select_rls` لـ `ordura_worker_apply` تحت `ordura.current_tenant_id`.
   - **الحذف الإلزامي لسياسات `Backfill` المؤقتة والتحقق من اختفائها:** تنفيذ `DROP POLICY integrations_migrator_backfill_rls ON public.integrations` و`DROP POLICY bpm_migrator_backfill_rls ON public.branch_partner_mappings`، مع فحص `pg_policies` داخل المعاملة للتثبت من أن عدد السياسات التي تشير إلى `migration_backfill_active` يساوي **`0`**، فيعود `ordura_migrator` محجوباً كلياً عن `DML` تحت `FORCE RLS`.
   - الإبقاء على جدول `partner_api_credentials` المعزول دون حذف حتى يصدر قرار مستقل لاحق بعد استكمال التحقق التشغيلي.

---

## 12. Open Decisions & Proof-of-Concept Items

### 12.1 القرارات المفتوحة المحفوظة دون افتراضات جديدة (`OPEN DECISIONS`)

| الرمز | النطاق | المسألة المفتوحة | سبب عدم افتراضها في `ERD v0.1` | الخيارات المطروحة للحسم |
| :---: | :--- | :--- | :--- | :--- |
| **`OD-01`** | `menu_items` (`B-3`) | **الأسعار والعملة والتوفر على مستوى الفروع (`Branch-Level Pricing & Availability`)** ورموز الأصناف الداخلية (`SKU`). | يختلف السعر والتوفر غالباً بين فروع السلسلة الواحدة؛ افتراض عمود `price` وحيد على `menu_items` يفرض نموذج تسعير غير معتمد. | (أ) جدول فرعي مستقبلي `branch_menu_item_overrides`، أو (ب) إبقاء `menu_items` سجلاً تعريفياً فقط في المرحلة 2. |
| **`OD-02`** | `branch_partner_mappings` | **علاقة تعدد المتاجر الخارجية للفرع الواحد (`Branch-to-External-Store Cardinality`)** داخل نفس الـ `Integration`. | قد يشغّل فرع جغرافي واحد متجرين افتراضيين (`Virtual Brands`) على نفس المنصة؛ لذا لم نضف `UNIQUE (branch_id, integration_id)` افتراضاً. | (أ) السماح بعلاقة `1 Branch : N external_store_id` داخل نفس `Integration`، أو (ب) فرض `1:1` عبر `UNIQUE (branch_id, integration_id)`. |
| **`OD-03`** | `branch_partner_mappings` & `ADR-003` | **نطاق حظر إعادة استخدام `external_store_id` عند تعدد التكاملات لنفس المصدر.** | يفرض هذا الـ `ERD` القيد `UNIQUE (integration_id, external_store_id)`؛ أما إذا وُجد تكاملان لنفس `source_id` فهل يُحظر التكرار على مستوى `source_id` عالمياً؟ | (أ) الاكتفاء بـ `UNIQUE (integration_id, external_store_id)`، أو (ب) تضمين `source_id` مقيداً بـ `(tenant_id, source_id, integration_id)` لفرض `UNIQUE (source_id, external_store_id)`. |
| **`OD-04`** | `integrations` (`B-1`) | **حقل تمييز التكاملات المتعددة لنفس `(tenant_id, source_id)`** (مثل `display_name` أو `environment`). | صُمم `integrations` ليسمح بتعدد التكاملات دون تحديد عمود وصفي في المرجع. | إضافة عمود وصفي اختياري بقرار صريح عند تصميم عقود `partners.py`. |
| **`OD-05`** | `Customer Ratings` (`B-2`) | **نموذج استيعاب وتخزين تقييمات ومراجعات العملاء المؤجل.** | مستبعد من `orders` في `v0.1` لعدم وجوده في `v1.1` و`v0.3.1.1`. | يؤجل لقرار معماري مستقل (`ADR`) وعقد استقبال وكيان منفصل لاحقاً. |
| **`OD-06`** | `integrations` (`v1.1 §10`) | **آلية تحديث علم `clock_skew_suspected` على `integrations` دون خرق `Single Write Owner`.** | تملك `IAM` الكتابة على `integrations` بينما تُرصد قيم `clock_skew_ms` في `Order Core` / `Ingestion`. | (أ) احتساب التنبيه استعلامياً دون كتابة على `integrations` من العامل، أو (ب) عرضه كمؤشر مراقبة تشغيلي في مسارات القراءة. |
| **`OD-07`** | `API Contracts` & `HMAC` (`Pipeline §12.1, §17`) | **الصيغة البايتية التفصيلية لدمج `Timestamp` مع `Raw Body` وأسماء ترويسات التوقيع وحساب `signature_fingerprint`.** | يثبت `Ingestion Pipeline v0.3.1.1 (§12.1)` وجوب حساب `HMAC` على الجسم الخام بالبايتات مع طابع زمني بنافذة 5 دقائق وفرادة `signature_fingerprint` لكل `Integration` (`IDM-5`)، لكنه يؤجل صراحةً في `§17` («عقود APIs: ... وترويسات التوقيع») تحديد الفاصل البايتي الدقيق (`Byte Framing`) وتمثيل الطابع الزمني وأسماء الترويسات؛ ويُحظر اختراع صيغة افتراضية خارج عقد الـ API. | حسم الصيغة البايتية الدقيقة لرسالة التوقيع وأسماء الترويسات في وثيقة `API Contracts` للمرحلة الثانية قبل تنفيذ كود `Intake` وتشغيل `POC-03A`. |
| **`OD-08`** | `RLS Context Security` (`§9.4.3`, `Pipeline A13`) | **مستوى إثبات هوية سياق `RLS` عبر جميع اتصالات التشغيل المعتمدة على سياق قابل للتغيير (`ordura_app`, `ordura_worker_parse`, `ordura_worker_apply`) عند افتراض تهديد تنفيذ SQL عشوائي تحت اتصال مخترق.** | يعتمد خط الأساس المعتمد حالياً (`Ingestion Pipeline v0.3.1.1 A13` و`Backend Architecture v0.1.2 §5.ج.1`) على كود Backend/Workers موثوق واستعلامات معلمية وضبط `SET LOCAL` (`ordura.current_tenant_id` و`ordura.is_platform_admin`). تحمي هذه الآلية من أخطاء الاستعلامات البرمجية وتسرب `Connection Pool`، لكنها لا تمنع اتصالاً مخترقاً (`ordura_app` أو `ordura_worker_parse` أو `ordura_worker_apply`) من استدعاء `set_config` والوصول إلى بيانات مؤسسة أخرى أو استدعاء بوابة `T2` ضمن الصلاحيات الممنوحة لذلك الدور (`§9.4.3.ب–د`)؛ ويُحظر إنشاء دالة `SECURITY DEFINER` ساذجة تقبل `tenant_id` أو `is_platform_admin` من العميل دون تحقق تشفيري مستقل. | يبقى الاختيار مفتوحاً لأصحاب القرار بين:<br>**(أ) خط الأساس المعتمد `A13`:** استمرار الاعتماد على Backend/Workers موثوقة واستعلامات معلمية 100% و`SET LOCAL` مع حواجز تقليص الأثر الفيزيائية (`GRANT`, حجب الأسرار، حجب `SELECT` التجاري في `T45`, والمشغلات)؛ **ويُحسم بقبول صريح وموثق من أصحاب القرار لنطاق الانكشاف الذي يوصّفه `POC-04 (5-A)`** لا بادعاء منع التزوير.<br>**(ب) خيار `Signed Context Assertion`:** اعتماد شهادة سياق موقعة يتحقق منها PostgreSQL، بحيث لا تعتمد سياسات `RLS` ودوال التفويض مباشرةً على قيم `tenant_id` أو `is_platform_admin` الخام التي يمررها الاتصال عبر `set_config` دون تحقق، بل تستخرج سياق التفويض الفعلي حصراً من شهادة موثقة داخل قاعدة البيانات ومرتبطة بالمعاملة الحالية. وبذلك لا يمنح تغيير `ordura.current_tenant_id` أو `ordura.is_platform_admin` يدوياً وصولاً أو صلاحية إدارية إضافية حتى لو نجح استدعاء `set_config` نفسه. ويجب ألا يوجد مسار احتياطي يرجع إلى قيم `Custom GUC` الخام عند غياب الشهادة أو فشل التحقق منها. تُحمى مادة التحقق من التعديل أو الاستبدال بواسطة أدوار التشغيل، ويظل أي سر تحقق متماثل أو مفتاح خاص للتوقيع خارج متناولها وفق الخوارزمية التي ستُعتمد. يتطلب هذا الخيار دراسة معمارية مستقلة (`ADR`) واجتياز معايير المنع الفعلي في `POC-04 (5-B)`، ويغطي سبعة محاور إلزامية: (1) ربط الشهادة بالمعاملة الحالية (`pg_current_xact_id()`)، (2) ربط السياق بالمؤسسة والهوية والدور — وللعمال بالمهمة (`job_id`) والهوية التشغيلية والعقد (`attempt_token` / `lease_expires_at`) لا بمجرد `tenant_id` يمرره الاتصال، (3) صلاحية الشهادة ومدتها (`TTL`)، (4) منع إعادة استخدامها في معاملة أخرى (`Anti-Replay`)، (5) حماية سلامة مادة التحقق من التعديل أو الاستبدال وعزل سر التحقق المتماثل أو المفتاح الخاص للتوقيع عن أدوار التشغيل، (6) أثر ذلك على أداء المعاملات، و(7) توافقه مع `Backend Architecture v0.1.2` و`Ingestion Pipeline v0.3.1.1`. **لا يُعتمد هذا الخيار تلقائياً، ولا يُعد منفذاً أو مختبراً ما دام مقترحاً.** |

### 12.2 عناصر إثبات المفهوم الإلزامية قبل اعتماد الترحيل (`Mandatory Proof-of-Concept Items — NOT EXECUTED YET`)

| الرمز | حالة التنفيذ | موضوع الـ `PoC` | شروط ومعايير القبول الواجب إثباتها عملياً على `PostgreSQL 18.4` |
| :---: | :---: | :--- | :--- |
| **`POC-01`** | `Pending (Not Executed)` | **بوابة تنفيذ `Order Core` الضيقة داخل `T2` (`T45`) وفصل `ordura_definer_releaser` وتتابع `I10`** | 1) فشل أي `SELECT` مباشر من `ordura_worker_apply` أو `ordura_worker_queue` على الأعمدة التجارية في جداول `Order Core` الخمسة (`permission denied`).<br>2) فشل استدعاء دوال `ordura_definer_order_core` عند غياب `ordura.current_tenant_id` أو اختلافه عن المؤسسة المستهدفة بفضل `FORCE RLS` و`NOBYPASSRLS`.<br>3) نجاح `ordura_definer_releaser` في إرجاع أعمدة المفتاح الأربعة فقط وعجزه عن قراءة أي عمود خامس.<br>4) بقاء ذرية `T2` وترتيب الأقفال `L1 -> L2 -> L3 -> L4` ومحو كل أثر في `Order Core` عند فشل `CAS` النهائي (`0 صفوف`).<br>5) إثبات استحالة إدخال `revision_no` غير متتابع أو ذي فجوة في `order_content_revisions` تحت التزامن وعند حدوث `ROLLBACK` (`I10`). |
| **`POC-02`** | `Pending (Not Executed)` | **القيد المؤجل `DEFERRABLE INITIALLY DEFERRED` لتدقيق `TM` (`AU-1`, `LF-3`) وحراس هوية الفاعل** | 1) إثبات فشل `COMMIT` حتمياً عند تحديث حالة المهمة يدوياً دون إدراج سطر مطابق في `ingestion_audit_logs` في نفس المعاملة.<br>2) إثبات رفض تسجيل `actor_user_id` تابع لمؤسسة أخرى أو بدور `BRANCH_SUPERVISOR`، ورفض تحويل مستخدم يملك `user_permissions` إلى `BRANCH_SUPERVISOR`. |
| **`POC-03`** | `Pending (Not Executed)` | **التحقق الشامل من عقد `HMAC` على `Raw Bytes` (`v0.3.1.1`) وواجهة `Pre-Auth` وتشفير وتدوير `AES-256-GCM`**<br>*(يضم **13 بند تحقق مرقماً**: `10` لعقد `HMAC` و`Intake` في `POC-03A` + `1` لعزل `Pre-Auth` في `POC-03B` + `2` لتشفير وتدوير `AES-256-GCM` في `POC-03C`؛ وبانتظار حسم `OD-07` دون افتراض صيغة مخترعة)* | **أولاً — `POC-03A`: اختبار عقد `HMAC` الأساسي وحدود `Intake / T1 / T1r` (`10` بنود — `Ingestion Pipeline v0.3.1.1 §2, §5.1, §5.4, §10.2, §12.1, §14`):**<br>1) استقبال جسم الطلب الأصلي كـ **`Raw Bytes`** مباشرةً دون تحليل أو تحويل قبل التحقق من التوقيع (`§2`, `§5.4 IN-2`, `§12.1`).<br>2) حساب `HMAC` باستخدام السر المشترك المسترجع عبر فك التشفير الموثق (`AES-256-GCM`) وليس عبر تجزئة أحادية الاتجاه (`§12.1`, `B-1`).<br>3) تضمين `Timestamp` في رسالة التوقيع وفق الصيغة البايتية التي يحسمها عقد الـ API (`OD-07`) والتحقق من نافذة الخمس دقائق (`§12.1`, `IDM-5`).<br>4) إثبات أن هوية `Integration` و`tenant_id` و`source_id` تُشتق **حصراً** من بيانات الاعتماد الموثقة، وليس من جسم `JSON` أو مسار الطلب (`§2`, `§12.1`).<br>5) رفض توقيع `HMAC` غير الصحيح بالرد `401` ودون حفظ أي صف (`0 rows`) (`§12.1`, `§14`).<br>6) رفض `Timestamp` الواقع خارج نافذة الـ 5 دقائق (قديماً أو مستقبلياً) بالرد `401` ودون حفظ أي صف (`§12.1`, `§14`).<br>7) رفض تعديل **بايت واحد فقط** في `Raw Body` بعد التوقيع (حتى لو كان مسافة بيضاء لا تغيّر دلالة `JSON`) بالرد `401` ودون حفظ أي صف (`§5.4 IN-2`, `§12.1`).<br>8) إثبات نجاح التحقق على الطلب الأصلي ذي تنسيق `JSON` غير قياسي المسافات/الترتيب كما ورد بايتاً ببايت دون إعادة تسلسل `JSON` (`§2`, `IN-2`).<br>9) إثبات أن القيد `UNIQUE (integration_id, signature_fingerprint)` (`IN-4`, `IDM-5`, `T03`, `D1`) يمنع إنشاء `raw_events` أو `processing_jobs` مكرر عند إعادة إرسال الطلب الموقّع نفسه (تتابعياً وبالتوازي)، ويعيد الإيصال الأصلي نفسه (`202` في `T1` للحمولة السليمة، و`400` في `T1r` للحمولة غير السليمة نحوياً).<br>10) إثبات عدم تغيّر ترتيب ومسؤوليات `Intake` و`T1` و`T1r` (إغلاق `Pre-Auth` قبل الحفظ، رفض `ordura_app` إدراج `APPLY_EVENT` أو `PARSE_RAW` بحالة غير معتمدة عبر `jobs_app_insert_t1_rls / t1r_rls`، وحفظ الحمولة غير السليمة نحوياً في `T1r` بحالة `REJECTED / MALFORMED_JSON` دون دخول `QUEUED` — `IN-3`).<br>**ثانياً — `POC-03B`: اختبار عزل واجهة `Pre-Auth` (`1` بند — `Backend Architecture v0.1.2 §5.ج.2`):**<br>11) إثبات أن `fn_preauth_lookup_credential` (`ordura_definer_auth`) تحت `FORCE RLS` و`NOBYPASSRLS` لا ترى سوى الاعتماد النشط غير المبطل وغير المنتهي المطابق لـ `ordura.preauth_key_prefix` وتعيد `0 صفوف` عند الغياب أو الإبطال أو تعطيل التكامل/المصدر.<br>**ثالثاً — `POC-03C`: اختبار تشفير `AES-256-GCM` وتدوير المفاتيح المتداخل (`2` بندان — `B-1`):**<br>12) إثبات سلامة التشفير وفك التشفير (`12-byte nonce`, `16-byte auth tag`, مفتاح `KEK` خارجي مرتبط بـ `kek_version`) وفشل فك التشفير فوراً عند العبث بأي بايت في النص المشفر أو الـ `Nonce` أو الـ `Tag`.<br>13) إثبات دعم مفتاحين نشطين متزامنين لنفس `integration_id` أثناء فترة التداخل الزمني (قبول الطلبات الموقعة بالمفتاح القديم أو الجديد معاً)، ثم رفض المفتاح القديم فوراً (`401`) بمجرد إبطاله (`is_revoked = true, is_active = false`) مع استمرار عمل المفتاح الجديد دون انقطاع. |
| **`POC-04`** | `Pending (Not Executed)` | **تأسيس ونقل ملكية `SCHEMA public`، إنشاء وملكية `SECURITY DEFINER` (`SET LOCAL ROLE`, `search_path`)، `ALTER DEFAULT PRIVILEGES`، تشديد الطابور والـ `Lease`، والاختبار الشامل لحدود سياق `Custom GUC` عبر أدوار التشغيل (`OD-08`)** | 1) **إثبات مسار التأسيس المختار فعلياً (`§9.2 أولاً`):**<br>• **`1-A` (المسار المدعوم — `SUPERUSER`):** نجاح التسلسل `GRANT CREATE ON DATABASE <target_database> TO ordura_migrator` -> `ALTER SCHEMA public OWNER TO ordura_migrator` -> `REVOKE CREATE ON DATABASE <target_database> FROM ordura_migrator` دون منح أي عضوية مؤقتة.<br>• **`1-B` (مشروط — لا يُنفذ إلا إذا اختير المسار B صراحةً):** إثبات فشل `ALTER SCHEMA` بحساب غير فائق عند غياب أيٍّ من الشروط الثلاثة (الملكية، `SET ROLE`، `CREATE ON DATABASE`)، وفشل منح العضوية من حساب لا يحمل `ADMIN OPTION` على `ordura_migrator`، ثم نجاح التسلسل `B-1..B-5` كاملاً.<br>• **التحقق بعد التأسيس في أي مسار:** `pg_namespace.nspowner` = `ordura_migrator`؛ `has_database_privilege('ordura_migrator', '<target_database>', 'CREATE') = false`؛ انعدام أي صف عضوية مؤقتة في `pg_auth_members` (بما فيه `<bootstrap_schema_owner>`) وانعدام أي عضوية لـ `ordura_app` أو `ordura_worker_*` أو `ordura_definer_*` عدا الاستثناء الوحيد المعتمد؛ ثم نجاح `ordura_migrator` في إنشاء الكائنات داخل `public` وتنفيذ بروتوكول `§9.5.أ` (`GRANT CREATE ON SCHEMA public` مؤقتاً ثم `SET LOCAL ROLE <definer_role>` و`CREATE OR REPLACE` وضبط `ACL` ثم `REVOKE CREATE ON SCHEMA public` قبل `COMMIT`) والتحقق من `pg_proc.proowner` و`pg_proc.proacl` و`pg_namespace.nspacl` وانعدام `PUBLIC EXECUTE` وأي `WITH GRANT OPTION` معلقة.<br>2) محاكاة هجوم إنشاء جدول أو دالة مخادعة في `pg_temp` وإثبات تجاهل دوال `SECURITY DEFINER` لها بفضل `SET search_path = pg_catalog, public, pg_temp` والتأهيل الصريح بـ `public.`.<br>3) إثبات فشل `CREATE SCHEMA` في قاعدة البيانات لـ `ordura_migrator` بعد سحب `CREATE ON DATABASE`، وفشل `CREATE TABLE / FUNCTION` في `public` لجميع أدوار التشغيل الأربعة وملاك الدوال الثلاثة بعد انتهاء معاملة الترحيل، وفشل أي دور تشغيل في تنفيذ `SET ROLE` لأي مالك دالة، والتحقق من `pg_default_acl` عالمياً وفي `public`.<br>4) إثبات قيود الطابور والـ `Lease` وسجل المحاولات (`§9.3.2` و`§9.4.1`): فشل `ordura_app` في إدراج `APPLY_EVENT` أو `PARSE_RAW` خارج مساري `T1 / T1r`؛ وفشل `ordura_worker_queue` في قراءة `canonical_event` أو `raw_payload` أو تعديل الأعمدة الـ 11 الثابتة أو تعديل مهمة نهائية أو تمديد `HB` لعقد منتهٍ؛ وفشل عامل قديم برمز `attempt_token` مستبدل في إكمال المهمة أو إغلاق المحاولة؛ ونجاح `Reaper` في إغلاق المحاولة بـ `'LEASE_EXPIRED'` بعد انتهاء `lease_expires_at` فقط وفشل تعديل أي محاولة مكتملة.<br>5) **اختبار حدود سياق `Custom GUC` (`§9.4.3` و`OD-08`) — مساران منفصلان بمعايير نجاح غير متداخلة، يُنفذان حصراً في بيئة اختبار معزولة وببيانات اصطناعية فقط:**<br>**`5-A` — خط الأساس `A13`: اختبار توصيف حدود الثقة (`Characterization` — وليس اختبار منع تزوير):** يثبت عملياً أن:<br>• `A-1`: اتصالاً مخترقاً يستطيع تغيير `Custom GUC` (`ordura.current_tenant_id`، و`ordura.is_platform_admin` لـ `ordura_app`) عبر `set_config`.<br>• `A-2`: تنفتح له عمليات عابرة للمؤسسات ضمن صلاحيات `GRANT` الفعلية لذلك الدور فقط.<br>• `A-3`: تُسجَّل بدقة النتائج الفعلية لكل دور مقابل التحليل الموثق في `§9.4.3.ب–د`: **(أ) `ordura_app`** — عمليات `SELECT / INSERT / UPDATE / DELETE` الممنوحة عبر الجداول بعد تغيير السياق وتزوير `is_platform_admin`؛ **(ب) `ordura_worker_parse`** — قراءة `raw_payload` لمؤسسة أخرى وعمليات الإدراج والتعديل المسموحة وتفاعلها مع `attempt_token`؛ **(ج) `ordura_worker_apply`** — الوصول إلى `integrations` (`AU-5`) و`branch_partner_mappings` و`processing_jobs` لمؤسسة أخرى واستدعاء دوال `fn_t2_*` بتمرير `p_tenant_id` مطابق.<br>• `A-4`: بقاء الحواجز الفيزيائية الموثقة فعالة حيث تنطبق (حجب `encrypted_signing_secret` و`encryption_nonce`، حجب `SELECT` المباشر لأعمدة `Order Core` التجارية (`T45`) و`raw_payload` عن `ordura_worker_apply` (`D14`)، منع كتابة `Order Core` من `ordura_app`، منع تعديل/حذف سجلات التدقيق والإصدارات، وحارس التدقيق المؤجل في `TM`).<br>• `A-5`: لا يُصنَّف نجاح تزوير السياق أو صمود الحواجز على أنه نجاح في منع `SQL Injection` أو إثبات لعزل قاعدة البيانات ضد اتصال مخترق.<br>**معيار النجاح في `5-A`:** إثبات السلوك الفعلي وتوثيق نطاق الانكشاف بدقة، ثم تحديد ما إذا كان الخطر مقبولاً ضمن نموذج الثقة `A13` **بقرار صريح من أصحاب القرار** في `OD-08`؛ ولا يوصف هذا المسار بأنه اجتياز لاختبار منع التزوير.<br>**`5-B` — `Signed Context Assertion`: اختبار المنع الفعلي (`Enforcement`) — مشروط باعتماد الخيار رسمياً بـ `ADR`؛ وقبل ذلك لا يُنفذ إلا كنموذج أولي لقياس الجدوى والأداء مقارنةً بـ `A13` دون اعتبار نجاحه اعتماداً:** يجب أن يثبت:<br>• `B-1`: إثبات أن تغيير قيمة `Custom GUC` يدوياً (مثل `ordura.current_tenant_id` أو `ordura.is_platform_admin` عند انطباقه) لا يغيّر سياق التفويض الفعلي الذي تعتمد عليه سياسات `RLS` ودوال التفويض، ولا يمنح وصولاً إلى مؤسسة أخرى، حتى لو نجح استدعاء `set_config` نفسه؛ لأن سياق التفويض الفعلي يُستخرج حصراً من شهادة تم التحقق منها داخل قاعدة البيانات ومرتبطة بالمعاملة الحالية. ويجب إثبات أن غياب الشهادة أو عدم صلاحيتها يؤدي إلى رفض عمليات الكتابة والتفويض، وإعادة `0 rows` في عمليات القراءة المقيدة بـ `RLS`، أو رفع استثناء تفويض عند استدعاء دوال البوابة، بحسب نوع العملية (`Fail-Closed`).<br>• `B-2`: رفض التوقيع غير الصحيح أو الحمولة المعبوث بها.<br>• `B-3`: رفض الشهادة منتهية الصلاحية.<br>• `B-4`: رفض الشهادة المرتبطة بمؤسسة أو دور أو هوية مختلفة.<br>• `B-5`: رفض إعادة استخدام الشهادة في معاملة أخرى.<br>• `B-6`: إثبات عدم إتاحة سر التحقق المتماثل أو المفتاح الخاص للتوقيع لأي من أدوار التشغيل، وإثبات عدم قدرة هذه الأدوار على تعديل مادة التحقق أو استبدالها. وفي حالة التوقيع غير المتماثل، لا يُشترط حجب المفتاح العام المستخدم للتحقق عن القراءة، بشرط حماية سلامته ومنع استبداله أو التلاعب به.<br>• `B-7`: ربط الشهادة لسياق العامل بالمهمة (`job_id`) والهوية التشغيلية والعقد المناسب (`attempt_token` / `lease_expires_at`)، لا بمجرد `tenant_id` يمرره الاتصال.<br>• `B-8`: نجاح العمليات المسموحة فقط عند وجود شهادة صحيحة ومطابقة للسياق المطلوب.<br>**معيار النجاح في `5-B`:** فشل جميع محاولات التزوير وإعادة الاستخدام، ونجاح العمليات الصحيحة ضمن نطاق الشهادة فقط. |

---

## 13. ERD Verification Checklist

### 13.1 قائمة التحقق من مطابقة التصميم للمرجعيات والقرارات المعتمدة (`Design Specification Alignment`)
*(تعبّر علامة `[x]` هنا حصراً عن اكتمال توثيق ومراجعة الاتساق داخل مسودة التصميم `0.1.6-draft` هذه، ولا تعني تنفيذه برمجياً):*

- [x] **عدم المساس بالمرجعيات والكود:** لم يُعدَّل `Ingestion Pipeline v0.3.1.1` ولا `Backend Architecture v0.1.2` ولا أي `ADR` أو `SQLAlchemy Model` أو `Alembic Migration`.
- [x] **تضييق سياسات `INSERT` والتقاطع الصارم بين `PERMISSIVE` و`RESTRICTIVE` (`§9.3` و`§9.4`):** تقسيم إدراج `ordura_app` على `processing_jobs` إلى سياستي `T1` و`T1r` لـ `PARSE_RAW` حصراً، وإزالة `USING (true)` عن تحديثات الطابور، وإضافة سياسات `AS RESTRICTIVE` المدمجة بـ `AND` دون أي سياسة واسعة تُبطل أثر سياسة أضيق.
- [x] **توحيد عدد أعمدة `processing_jobs` (`29` عموداً) وتفكيك عمليات `ordura_worker_queue` السبع وربط الـ `Lease` وسجل المحاولات (`§5.2`, `§7.4`, `§9.3.2`):** مطابقة الـ `29` عموداً (`11` ثابتة + `14` تشغيلية + `4` تتبع)، وربط كل انتقال وعمود بملكية `attempt_token` وصلاحية `lease_expires_at` مع توضيح حدود الثقة في الدور المشترك وتمييز إغلاق العامل عن إغلاق `Reaper` في `job_attempt_history`.
- [x] **استكمال متطلبات نقل ملكية المخطط `public` وعضوية الأدوار وبروتوكول `SECURITY DEFINER` على `PostgreSQL 18` (`§9.1`, `§9.2`, `§9.5.أ`, `§11.1`):** توثيق المنح المؤقت ثم السحب الفوري لصلاحية `CREATE ON DATABASE <target_database>` حول `ALTER SCHEMA public OWNER TO ordura_migrator` والتمييز بينها وبين `CREATE ON SCHEMA public`، واعتماد الإنشاء المباشر للدوال تحت `SET LOCAL ROLE <definer_role>` بلا نافذة `PUBLIC EXECUTE` وبلا `WITH GRANT OPTION` معلقة.
- [x] **توسيع تحليل مخاطر `Custom GUC` عبر أدوار التشغيل وحتمية `Backfill` على مستوى الزوج المتميز ومطابقة `POC-03 / POC-04` (`§9.4.2`, `§9.4.3`, `§11.2`, `§12`):** تحليل أثر تغيير السياق في `ordura_app` و`ordura_worker_parse` و`ordura_worker_apply` وتوسيع `OD-08` و`POC-04 (5-A / 5-B)`، وجعل `Backfill` حتمياً على مستوى كل زوج متميز `DISTINCT (tenant_id, source_id)` مع قفل تنسيق معاملي دون فرض `UNIQUE(tenant_id, source_id)` دائم، وبقاء `OD-07` و`OD-08` مفتوحين وكافة اختبارات `PoC` غير منفذة `[ ]`.
- [x] **استكمال مساري `Bootstrap` وفصل معايير `POC-04 (5)` (`§9.2`, `§11.1`, `§9.4.3`, `§12.1 OD-08`, `§12.2 POC-04`):** توثيق المسار A (`SUPERUSER` — المدعوم، بلا عضوية مؤقتة) والمسار B (`Non-Superuser` — مشروط وغير مدعوم حتى اجتياز `POC-04 (1-B)`، بعضوية مؤقتة يمنحها `SUPERUSER` أو حامل `ADMIN OPTION` ثم تُسحب مع `CREATE ON DATABASE`)، وفصل `POC-04 (5)` إلى `5-A` (توصيف حدود الثقة تحت `A13`) و`5-B` (إثبات أن تغيير `Custom GUC` يدوياً لا يغيّر سياق التفويض الموثوق ولا يتجاوز سياسات `RLS` أو دوال التفويض عند اعتماد `Signed Context Assertion`، مع عدم وجود مسار احتياطي إلى القيم الخام)، دون حسم `OD-08` أو اعتبار الخيار ب معتمداً أو منفذاً.

### 13.2 بوابة التنفيذ والاختبارات المعلقة قبل الاعتماد النهائي (`Execution & PoC Gate — NOT EXECUTED YET`)
*(تبقى جميع هذه البنود غير مؤشرة `[ ]` لأنها لم تُشغَّل فعلياً بعد، ويمثل تنفيذها وتوثيق نتائجها شرطاً إلزامياً قبل تحويل الوثيقة من `Draft – Pending PoC Verification` إلى معتمدة):*

- [ ] تنفيذ واجتياز **`POC-01`** (بوابة `T45` المملوكة لـ `ordura_definer_order_core`, فصل `ordura_definer_releaser`, ذرية `T2`, وتتابع `I10`).
- [ ] تنفيذ واجتياز **`POC-02`** (القيد المؤجل `DEFERRABLE INITIALLY DEFERRED` لمعاملة `TM` وحراس هوية الفاعل وتخفيض الدور).
- [ ] تنفيذ واجتياز **`POC-03`** (البنود الـ **`13`**: `POC-03A [1..10]` لعقد `HMAC` على `Raw Bytes` ومنع التكرار `IDM-5` وحدود `T1/T1r` بعد حسم `OD-07`، و`POC-03B [11]` لعزل `Pre-Auth`، و`POC-03C [12..13]` لتشفير وتدوير `AES-256-GCM`).
- [ ] تنفيذ واجتياز **`POC-04`** (البنود الـ **`5`**: مسار التأسيس المختار لنقل ملكية `public` (`1-A` المدعوم أو `1-B` المشروط) مع انعدام الصلاحيات والعضويات المؤقتة بعده، الإنشاء الذري لدوال `SECURITY DEFINER` عبر `SET LOCAL ROLE` ومالك المخطط `ordura_migrator`, مقاومة اختطاف `pg_temp`, فحص `pg_default_acl`, تشديد عمليات الطابور والـ `Lease` وسجل المحاولات، وحدود سياق `Custom GUC` بمساريها `5-A` (توصيف `A13`) و`5-B` (منع فعلي مشروط) لقرار `OD-08`).
- [ ] تنفيذ بوابة الفحص الحي للقراءة فقط (`Verify Gate` — القسم `11.1`) على قاعدة البيانات المستهدفة قبل كتابة أي ترحيل `Alembic`.
- [ ] بناء واجتياز مصفوفة اختبارات المرحلة الثانية (`T01` إلى `T53`) وفحوص الثوابت (`I1` إلى `I10`) بعد اعتماد الترحيلات والكود.

---

## 14. Revision History & Changelog

| الإصدار | التاريخ | الحالة | ملخص التغييرات المنفذة |
| :---: | :---: | :---: | :--- |
| `0.1.0-draft` | `2026-11-28` | `Draft` | الإنشاء الأولي لمسودة `ORDURA – Database Design & ERD v0.1` استناداً إلى جرد المرحلة الأولى والمرجعيتين `Ingestion Pipeline v0.3.1.1` و`Backend Architecture v0.1.2` والقرارات `B-1`..`B-3` وقرارات التطبيع. |
| `0.1.1-draft` | `2026-11-29` | `Draft` | **مراجعة تصحيحية أمنية وبنيوية شاملة:**<br>1. استكمال صلاحيات `GRANT` وسياسات `FORCE RLS` صراحةً لـ `ordura_definer_order_core` و`ordura_definer_auth`، وفصل واجهة `Releaser` العابرة للمؤسسات في دور مستقل `ordura_definer_releaser` مقيد بأعمدة المفتاح الأربعة فقط، وإضافة سياسات قراءة `delivery_partners` للعمال، وتحديد آلية سياسة `Backfill` المؤقتة لـ `ordura_migrator`.<br>2. تصحيح إعداد `SECURITY DEFINER` إلى `SET search_path = pg_catalog, public, pg_temp` مع تأهيل الكائنات وحجب `CREATE` على `public` وبروتوكول إنشاء ذري بلا نافذة `PUBLIC EXECUTE` وإضافة `POC-04`.<br>3. إصلاح خطة `ALTER DEFAULT PRIVILEGES` باستخدام `FOR ROLE` والتمييز بين المستوى العالمي والمخططي، وإضافة `Blanket REVOKE` شامل قبل إعادة المنح وتثبيت `partner_api_credentials` على `NONE`.<br>4. استكمال السجل الكامل لقيود `CHECK` المسماة في القسم `7.3` عبر جميع الجداول المعنية شاملةً تنافي علامتي الحداثة في `order_content_revisions` وقيود الأسطر والأسعار والكميات.<br>5. توثيق الآلية الفيزيائية لتثبيت `I10` (تتابع `revision_no` بلا فجوات تحت قفل `orders FOR UPDATE` ومشغل `trg_ocr_enforce_gapless_sequence`).<br>6. إضافة حراس تطابق مؤسسة وهوية المستخدم (`actor_user_id` في `order_status_history` و`ingestion_audit_logs` مع معالجة `PLATFORM_SUPER_ADMIN`، ومراجعة `granted_by_user_id`، ومنع تحويل مستخدم يملك `user_permissions` إلى `BRANCH_SUPERVISOR` عبر `trg_users_role_permission_guard`).<br>7. تفصيل خطة ترحيل `branch_partner_mappings` لبيانات حية وفق `Verify -> Expand -> Backfill -> Validate -> Contract`.<br>8. فصل قائمة مطابقة التصميم `[x]` عن اختبارات `PoC` والمرحلة الثانية غير المنفذة `[ ]` والإبقاء على `OD-01`..`OD-06` وحالة الوثيقة `Draft`. |
| `0.1.2-draft` | `2026-11-29` | `Draft – Pending PoC Verification` | **مراجعة تصحيحية مستهدفة لأمان واتساق PostgreSQL في ستة محاور:**<br>1. **مصفوفة تغطية `RLS` الكاملة (`§9.3` و`§9.4`):** بناء مصفوفة شاملة تربط جميع الجداول الـ 26 والأدوار الثمانية بحالة `RLS / FORCE RLS` والعمليات الممنوحة واسم السياسة وشروط `USING` و`WITH CHECK` ونطاق الوصول، مع استكمال السياسات الناقصة (`integrations` لـ `ordura_worker_apply` في `AU-5`، وسياسات كتابة `source_configs` و`source_status_mapping_*`، وتسوية `raw_events` في `TM` لـ `ordura_app`) وتشديد `WITH CHECK` على `security_audit_logs` و`users`.<br>2. **تضييق صلاحيات `processing_jobs` و`job_attempt_history` (`§5.2`, `§7.4`, `§9.3.2`):** حماية الأعمدة الـ 11 الثابتة في `processing_jobs` عبر قوائم `GRANT UPDATE (column_list)` مستقلة لكل دور ومشغل `trg_jobs_immutable_cols_guard` وحارس الحذف `trg_jobs_purger_delete_guard`؛ وفصل عمليات `job_attempt_history` إلى `INSERT` مفتوح في `TC` فقط (`ordura_worker_queue`) وإغلاق وحيد لمرة واحدة (`OLD.outcome IS NULL`) وحذف محكوم بأهلية السنة (`trg_job_attempts_write_once_guard` + `trg_job_attempts_purger_delete_guard`).<br>3. **تصحيح نقل ملكية `SECURITY DEFINER` و`ALTER DEFAULT PRIVILEGES` (`§9.1`, `§9.2`, `§9.5.أ`):** فصل خطوة التأسيس الإدارية (`postgres` / DBA) عن ترحيلات `ordura_migrator`، واعتماد عضوية `WITH INHERIT FALSE, SET TRUE, ADMIN FALSE` على ملاك الدوال الثلاثة، والمنح المؤقت لـ `CREATE ON SCHEMA public` لحظة `OWNER TO` ثم سحبه الفوري قبل `COMMIT` في المعاملة نفسها دون بقاء أي صلاحيات زائدة ودون نافذة `PUBLIC EXECUTE`.<br>4. **توحيد سياسة `Backfill` واستثناء `permissions` (`§5.1`, `§9.4.2`, `§11.2`):** بذر `permissions` بواسطة `ordura_migrator` في `Expand` قبل تفعيل `FORCE RLS`، وحصر سياسة `ordura.migration_backfill_active` بدور `ordura_migrator` على `integrations` و`branch_partner_mappings` فقط أثناء `Backfill / Validate` وحذفها بـ `DROP POLICY` في `Contract` مع توضيح أن `TO ordura_migrator` هو حد المصادقة الفعلي.<br>5. **تصحيح وتوحيد عدّ الجداول النطاقية الجديدة (`§3.1`, `§11.2`):** تثبيت القائمة المرقمة للجداول الجديدة البالغة **`17` جدولاً جديداً** (`7` قائمة ومحدثة من المرحلة الأولى + `17` جديدة = `24` جدولاً نطاقياً نشطاً، مع عزل `partner_api_credentials` واستثناء `alembic_version`) وتوثيق سبب الخطأ اللفظي (`16`) في المسودة السابقة.<br>6. **استكمال مواصفة `POC-03` لعقد `HMAC` وتسجيل `OD-07` (`§12.1`, `§12.2`, `§13.2`):** تفصيل المتطلبات الـ 12 لعقد `HMAC` في `Ingestion Pipeline v0.3.1.1` وفصلها إلى ثلاث حزم (`POC-03A` و`POC-03B` و`POC-03C`) دون اختراع فاصل أو صيغة بايتية غير معتمدة، وتسجيل حسم دمج `Timestamp` و`Raw Body` وترويسات التوقيع في `OD-07` ضمن `API Contracts`، مع إبقاء كافة اختبارات `PoC` غير المنفذة بحالة `[ ]`. |
| `0.1.3-draft` | `2026-12-03` | `Draft – Pending PoC Verification` | **جولة التصحيح النهائية لأمان الطابور وسياسات `RLS` وملكية المخطط والدوال والاتساق على `PostgreSQL 18.4`:**<br>1. **تضييق سياسات `INSERT` لـ `ordura_app` على `processing_jobs` وفق `T1` و`T1r` (`§9.4.1`):** استبدال سياسة الإدراج العامة بسياستين صريحتين (`jobs_app_insert_t1_rls` لـ `PARSE_RAW / QUEUED` و`jobs_app_insert_t1r_rls` لـ `PARSE_RAW / REJECTED / MALFORMED_JSON`) تمنعان إدراج `APPLY_EVENT` أو أي حالة ابتدائية غير معتمدة.<br>2. **تشديد وصول `ordura_worker_queue` وربط العمليات السبع بملكية المهمة والـ `Lease` (`§7.4`, `§9.3.2`, `§9.4.1`):** استبدال `USING (true) / WITH CHECK (true)` في تحديث المهام بسياسة `jobs_worker_queue_lifecycle_update_rls` مقيدة بالحالات غير النهائية المؤهلة + سياسات `AS RESTRICTIVE` المدمجة بـ `AND` (`jobs_runtime_update_guard_restrictive_rls` و`jah_open_only_restrictive_rls`) + ربط المشغلات بصلاحية `lease_expires_at` ورمز `attempt_token` ومطابقة المهمة الأب في `job_attempt_history` مع التمييز الصريح بين إغلاق العامل المالك للعقد وإغلاق `Reaper` بـ `LEASE_EXPIRED` وتوثيق حدود الثقة في الدور المشترك.<br>3. **تصحيح عضوية الأدوار وملكية `SCHEMA public` وبروتوكول إنشاء `SECURITY DEFINER` (`§9.1`, `§9.2`, `§9.5.أ`):** إزالة التعارض في صياغة العضوية بحصرها في الاستثناء الإداري الوحيد (`ordura_migrator` بـ `WITH INHERIT FALSE, SET TRUE, ADMIN FALSE` على ملاك الدوال الثلاثة)، ونقل ملكية `SCHEMA public` إلى `ordura_migrator` في خطوة التأسيس ليملك حق منح وسحب `CREATE` مؤقتاً دون `WITH GRANT OPTION` معلقة، واعتماد الإنشاء المباشر تحت `SET LOCAL ROLE <definer_role>` لضمان نجاح الإنشاء والاستبدال المستقبلي (`CREATE OR REPLACE`) بلا نافذة `PUBLIC EXECUTE`.<br>4. **معالجة موثوقية سياق `Tenant` و`PLATFORM_SUPER_ADMIN` داخل `RLS` (`§9.4.3`, `OD-08`, `POC-04`):** توثيق دورة حياة ومصدر متغيرات السياق الستة وعزل `Connection Pool`، والإقرار الصريح بأن متغيرات `SET LOCAL` لا تمثل إثبات هوية تشفيرياً ضد تنفيذ SQL حر في `ordura_app`، وتحليل وتقييم خيار الشهادة الموقعة المقترنة بـ `pg_current_xact_id()` في القرار المفتوح **`OD-08`** مع إضافة اختبار عملي لها في `POC-04 (5)`.<br>5. **جعل `Backfill` حتمياً بالكامل عند تعدد `Integrations` (`§9.4.2`, `§11.2`):** تحديد السلوك الحتمي لعدد التكاملات المطابقة (`0` إنشاء واحد، `1` ربط وحيد، `> 1` حظر الاختيار العشوائي واشتراط جدول تعيين صريح `migration_bpm_integration_overrides` مع إيقاف `Validate` بـ `RAISE EXCEPTION` عند بقاء أي غموض).<br>6. **توحيد عدد أعمدة `processing_jobs` (`§5.2`, `§9.3.1`, `§9.3.2`):** تصحيح العدد الكلي في جميع الأقسام إلى **`29` عموداً** (`11` ثابتة = `8 + 2 + 1`، و`14` تشغيلية = `9 + 5`، و`4` تتبع اختصاصي، مع رؤية `ordura_worker_queue` لـ `28` عموداً بعد حجب `canonical_event`).<br>7. **تصحيح ومطابقة عدد متطلبات `HMAC` في `POC-03` (`§12.2`, `§13.1`, `§13.2`):** فك دمج حالات الرفض الثلاث التي كانت مجمعة في البند 5 بالنسخة السابقة، وتوحيد الترقيم الفعلي عند **`13` بند تحقق مرقماً** (`10` لعقد `HMAC` وحدود `Intake` في `POC-03A` + `1` لعزل `Pre-Auth` في `POC-03B` + `2` لتشفير وتدوير `AES-256-GCM` في `POC-03C`) مع بقاء `OD-07` وكافة اختبارات `PoC` غير المنفذة بحالة `[ ]`. |
| `0.1.4-draft` | `2026-12-03` | `Draft – Pending PoC Verification` | **مراجعة تصحيحية محدودة في ثلاثة محاور لاستكمال شروط `PostgreSQL 18` وحدود الثقة وحتمية الترحيل:**<br>1. **استكمال متطلبات الصلاحيات اللازمة لنقل ملكية المخطط `public` (`§9.1`, `§9.2`, `§9.5.أ`, `§11.1`, `POC-04`):** توثيق التسلسل الرسمي القابل للتنفيذ في `Bootstrap Prerequisite` بمنح صلاحية `CREATE ON DATABASE <target_database>` مؤقتاً إلى `ordura_migrator` عبر `postgres / DBA` قبل `ALTER SCHEMA public OWNER TO ordura_migrator` ثم سحبها فوراً (`sql-alterschema.html`)، وتوضيح الفرق بين `CREATE ON DATABASE` و`CREATE ON SCHEMA public` وبقاء قدرة `ordura_migrator` الكاملة على إنشاء الكائنات داخل `public` بصفته مالكه دون الاحتفاظ بصلاحية إنشاء مخططات جديدة.<br>2. **توسيع تحليل مخاطر `Custom GUC` وحدود الثقة ليشمل جميع أدوار التشغيل (`§9.4.3`, `§9.5.ب`, `OD-08`, `POC-04 (5)`):** إضافة مصفوفة تمايز الثقة عبر الأدوار الأربعة (`ordura_app`, `ordura_worker_parse`, `ordura_worker_apply`, `ordura_worker_queue`)، وتحليل الأثر التفصيلي لتزوير `ordura.current_tenant_id` في `ordura_worker_parse` و`ordura_worker_apply` (بما في ذلك تحوّل فحص `current_setting(...) = p_tenant_id` داخل دوال `fn_t2_*` إلى فحص اتساق شكلي تحت اتصال مخترق مع استمرار حجب `SELECT` التجاري في `T45`)، ومراجعة الأثر الكامل لتزوير `ordura.is_platform_admin = 'true'` عبر كافة جداول وسياسات `ordura_app` مقابل الحواجز الفيزيائية الفعلية، وتوسيع `OD-08` و`POC-04 (5: أ–د)` مع بقاء القرارات المفتوحة واختبارات `PoC` دون حسم أو تنفيذ مسبق.<br>3. **جعل إنشاء `Integration` أثناء `Backfill` حتمياً على مستوى الزوج المتميز `DISTINCT (tenant_id, source_id)` (`§9.4.2`, `§11.2`):** تعديل مرحلة `Backfill` لتعمل على مجموعات الأزواج المتميزة (`source_id = bpm.delivery_partner_id`) تحت قفل تنسيق معاملي يمنع إنشاء تكامل مكرر دون فرض قيد `UNIQUE(tenant_id, source_id)` دائم، وتجميع `bool_or(bpm.is_active)` عبر جميع فروع الزوج لإنشاء سجل `Integration` واحد فقط عند `match_count = 0` وربط كافة فروع الزوج به، مع الإبقاء على قواعد `match_count = 1` و`match_count > 1` وبوابة الإيقاف في `Validate`. |
| `0.1.5-draft` | `2026-12-03` | `Draft – Pending PoC Verification` | **تعديلان جراحيان فقط:**<br>1. **استكمال مسار `Bootstrap` لمالك المخطط `public` (`§9.2`, `§11.1`, `POC-04 (1)`):** الفصل بين المسار A (`SUPERUSER` — المسار الوحيد المدعوم عملياً، بلا عضوية مؤقتة لأن `SUPERUSER` يتجاوز شرطي الملكية و`SET ROLE`) والمسار B (`Non-Superuser` — بديل مشروط يقتصر على خطوة `ALTER SCHEMA` وغير مدعوم حتى اجتياز `POC-04 (1-B)`، يستلزم أن يكون المنفذ مالك `public` الحالي وأن يمنحه `SUPERUSER` أو حامل `ADMIN OPTION` عضوية مؤقتة `GRANT ordura_migrator TO <bootstrap_schema_owner> WITH INHERIT FALSE, SET TRUE, ADMIN FALSE` تُسحب فور النقل مع `CREATE ON DATABASE`)، مع حظر أي عضوية مؤقتة لأدوار التشغيل أو ملاك الدوال، وتحديث `POC-04 (1)` للتحقق من المسار المختار ومن انعدام الصلاحيات والعضويات المؤقتة بعده.<br>2. **فصل معايير نجاح `POC-04 (5)` و`OD-08` (`§9.4.3`, `§12.1`, `§12.2`, `§13`):** إعادة تنظيم `POC-04 (5)` إلى المسار `5-A` (توصيف حدود الثقة تحت `A13`: إثبات قدرة الاتصال المخترق على تغيير `Custom GUC` ونطاق الانكشاف وصمود الحواجز الفيزيائية، بمعيار نجاح هو التوثيق الدقيق وقرار صريح بقبول الخطر، دون وصفه بمنع التزوير) والمسار `5-B` (المنع الفعلي لخيار `Signed Context Assertion` المشروط باعتماده: ثمانية معايير رفض/قبول تشمل ربط سياق العامل بالمهمة والعقد)، مع بقاء `OD-08` مفتوحاً وعدم اعتماد أي خيار وبقاء جميع اختبارات `PoC` بحالة `Pending (Not Executed)`. |
| `0.1.6-draft` | `2026-12-04` | `Draft – Pending PoC Verification` | **تصحيح تقني محدود لمعايير `Signed Context Assertion` (`§9.4.3.هـ`, `§12.1 OD-08`, `§12.2 POC-04 (5-B)`, `§13.1`):** استبدال اشتراط فشل تغيير `Custom GUC` نفسه بإثبات أن تغيير قيمته يدوياً لا يغيّر سياق التفويض الموثوق ولا يمنح وصولاً عابراً للمؤسسات عند اعتماد الشهادة الموقعة؛ وتثبيت أن جميع سياسات `RLS` ودوال التفويض تستخرج السياق من واجهة تحقق موثوقة داخل PostgreSQL دون الرجوع إلى القيم الخام أو مسار احتياطي غير موثق، مع توضيح نتائج فشل التحقق وحماية مادة التحقق وربط الشهادة بالمعاملة وهوية العامل والمهمة والعقد. |
