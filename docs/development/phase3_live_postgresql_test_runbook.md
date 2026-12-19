# دليل تشغيل اختبارات PostgreSQL الحية للمرحلة 3 (`Phase 3 Live PostgreSQL Test Runbook`)

> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)**\
> **النطاق:** الدليل التشغيلي المعتمد لتشغيل حزمة اختبارات التحقق الحي الثلاثة عشر لـ `Phase 3 Backend Prep` في [`tests/test_phase3_live_catalog_and_apply_event_gate.py`](../../tests/test_phase3_live_catalog_and_apply_event_gate.py) (المدمجة في `main` عبر **PR #8** بالـ Merge Commit `9e347f8e1914eb2615ebda7a093299aee72a7298`) على مثيل PostgreSQL `18.4` المعزول (`127.0.0.1:15432 / ordura_test`) عند **`REV_006 = b2c3d4e5f606`**.\
> **تاريخ الإنشاء:** `2026-12-19` | **المرجعيات الحاكمة:** [`docs/planning/ordura_phase3_backend_prep_plan_v1.0.3.md`](../planning/ordura_phase3_backend_prep_plan_v1.0.3.md) (`§8.2`) · [`docs/development/ordura_test_isolated_setup.md`](./ordura_test_isolated_setup.md) · [`tests/db_guard.py`](../../tests/db_guard.py) · [`tests/conftest.py`](../../tests/conftest.py)
>
> **عزل صارم عن بيئة التطوير والإنتاج:** يستهدف هذا الدليل **حصراً** قاعدة الاختبار المعزولة `ordura_test` على المنفذ `127.0.0.1:15432`. يُمنع قطعياً تشغيل هذه الاختبارات على قاعدة التطوير `ordura_dev` أو المنفذ `5432` أو أي قاعدة بيانات دائمة أو إنتاجية (لتهيئة قاعدة التطوير المحلية انظر الدليل المنفصل [`docs/development/ordura_dev_bootstrap_and_seed.md`](./ordura_dev_bootstrap_and_seed.md)).
>
> **ملاحظة حول السجل التاريخي والمرجعيات:** وقع اجتياز بوابة `B1` السابق (`13/13 PASS` عبر التفويضين `AUTH02` و`AUTH03`، بالإضافة إلى `23/23` انحدار إلزامي في `AUTH03`) **قبل دمج PR #8**؛ وقد دمج **PR #8** ملف الحزمة وتسجيلاتها في `main` **دون إعادة تشغيل الاختبارات الحية**. كما يُشار إلى أن الإشارة الواردة في ملف الجذر المجمّد [`README.md`](../../README.md) إلى `REV_004` هي **مرجع قديم**؛ فالإصدار المعتمد لقاعدة الاختبار في المرحلة 3 هو **`REV_006 = b2c3d4e5f606`** (بلا `Migration 007`).

---

## 1. مواصفات بيئة الاختبار المعزولة (`Environment`)

### 1.1 المحرك، المنفذ، القاعدة، القالب، وإصدار المخطط

| العنصر | القيمة المعتمدة | المرجع المصدري |
| :--- | :--- | :--- |
| **نظام التشغيل والبيئة** | Windows 11 Pro (تشغيل محلي مباشر `Bare-Metal` بلا Docker)، Python `3.13.x` داخل بيئة افتراضية محلية `.\venv` تُنشأ في النسخة النظيفة (راجع القسم `3` لتسجيل الإصدار الفعلي) | [`AGENTS.md`](../../AGENTS.md) · [`requirements.txt`](../../requirements.txt) |
| **محرك قاعدة البيانات** | **PostgreSQL `18.4`** (مثيل معزول مستقل عن خدمة التطوير) | [`tests/test_phase3_live_catalog_and_apply_event_gate.py`](../../tests/test_phase3_live_catalog_and_apply_event_gate.py) |
| **المضيف والمنفذ المعزول** | **`127.0.0.1:15432`** (الافتراضي في `DEFAULT_ISOLATED_PG_PORT = 15432`) | [`tests/db_guard.py`](../../tests/db_guard.py) |
| **قاعدة الاختبار المستهدفة** | **`ordura_test`** (القائمة البيضاء الحصرية لنطاق `scope="functional"`) | `ALLOWED_FUNCTIONAL_TEST_DBS` في [`tests/db_guard.py`](../../tests/db_guard.py) |
| **قالب الاستعادة النظيف** | **`ordura_test_rev006_template`** (انظر خطوات الإنشاء والاستعادة في [`ordura_test_isolated_setup.md`](./ordura_test_isolated_setup.md)) | [`PROJECT_STATUS.md`](../project/PROJECT_STATUS.md) (`§5-C`) |
| **إصدار مخطط Alembic** | **`REV_006 = b2c3d4e5f606`** (السلسلة الخطية المجمدة `001 → 006`؛ لا وجود لـ `Migration 007`) | `REV_006` في [`tests/test_phase3_live_catalog_and_apply_event_gate.py`](../../tests/test_phase3_live_catalog_and_apply_event_gate.py) |
| **الجداول و`FORCE RLS`** | **`24` جدولاً تطبيقياً** (`ENABLE + FORCE RLS` على `24/24`) + `alembic_version`، وجميع العناصر الـ `25` مملوكة لـ `ordura_migrator` | `EXPECTED_REV006_24_APP_TABLES` |

**الجداول التطبيقية الـ `24` المتحقَّق منها عند `REV_006`:**
`tenants` · `branches` · `users` · `user_branch_assignments` · `delivery_partners` · `partner_api_credentials` · `branch_partner_mappings` · `security_audit_logs` · `integrations` · `source_status_mapping_versions` · `source_status_mapping_entries` · `source_configs` · `raw_events` · `processing_jobs` · `job_attempt_history` · `orders` · `order_items` · `order_status_history` · `order_content_revisions` · `order_content_revision_items` · `menu_items` · `partner_menu_item_mappings` · `auth_sessions` · `auth_refresh_tokens`.

### 1.2 الأدوار الثمانية والعضويات الثلاث وصلاحيات القاعدة (`Database ACL`)

تتحقق الحزمة (`S0`) من وجود **الأدوار الثمانية (`EXPECTED_REV006_ALL_ROLES`)** بالضبط، مع تعطيل كافة الخصائص الخطرة الست (`rolsuper`, `rolinherit`, `rolcreaterole`, `rolcreatedb`, `rolbypassrls`, `rolreplication = false`):

1. **خمسة أدوار تسجيل دخول (`EXPECTED_REV006_LOGIN_ROLES` — `LOGIN`):**
   - `ordura_migrator` (مالك المخطط والترحيلات وفاحص `alembic check` والمسابر السلبية المتراجعة في `L1-05`/`L2-02`)
   - `ordura_app` (دور التطبيق المباشر لواجهات FastAPI وخدمات الكتالوج تحت `FORCE RLS`)
   - `ordura_worker_queue` (دور طابور العمال والـ `Heartbeat` والـ `Reaper` والصيانة)
   - `ordura_worker_parse` (دور مرحلة `PARSE_RAW` بلا أي قراءة للكتالوج)
   - `ordura_worker_apply` (دور مرحلة `APPLY_EVENT / T2` بصلاحية `SELECT` فقط على `partner_menu_item_mappings` تحت `FORCE RLS`)
2. **ثلاثة أدوار بوابات `SECURITY DEFINER` (`EXPECTED_REV006_NOLOGIN_ROLES` — `NOLOGIN`, `PASSWORD NULL`):**
   - `ordura_definer_order_core`
   - `ordura_definer_releaser`
   - `ordura_definer_auth`
3. **العضويات الثلاث الحصرية في `pg_catalog.pg_auth_members` (`EXPECTED_REV006_MEMBERSHIPS`):**
   - `ordura_definer_order_core` ← `ordura_migrator` (`INHERIT FALSE, SET TRUE, ADMIN FALSE`)
   - `ordura_definer_releaser` ← `ordura_migrator` (`INHERIT FALSE, SET TRUE, ADMIN FALSE`)
   - `ordura_definer_auth` ← `ordura_migrator` (`INHERIT FALSE, SET TRUE, ADMIN FALSE`)
4. **صلاحيات قاعدة البيانات (`pg_database.datacl`):**
   - صفر صلاحيات لـ `PUBLIC`، صفر `CREATE` لغير المالك، وصفر `WITH GRANT OPTION`.
   - صلاحية `CONNECT` حصرية للأدوار الخمسة في `EXPECTED_REV006_LOGIN_ROLES`.
   - صلاحية `TEMPORARY` حصرية للأدوار الثلاثة في `EXPECTED_REV006_TEMP_ROLES`: `ordura_app`، و`ordura_worker_queue`، و`ordura_worker_apply`.

### 1.3 متغيرات الـ DSN الخمسة وآليات الإعداد الآمنة

تعتمد الحزمة حصراً على **خمسة متغيرات بيئة معزولة حسب الدور** (مستخرجة من [`backend/app/core/config.py`](../../backend/app/core/config.py)، و[`.env.example`](../../.env.example)، و[`tests/conftest.py`](../../tests/conftest.py))، ولا تتطلب **أيٌّ** من الاختبارات الثلاثة عشر متغير `ORDURA_BOOTSTRAP_ADMIN_URL` أو حساب `postgres` المميز (`superuser`):

| متغير البيئة (`Env Var`) | الدور المطلوب حرفياً | دالة الحراسة في `tests/conftest.py` |
| :--- | :--- | :--- |
| `ALEMBIC_DATABASE_URL` | `ordura_migrator` | `require_test_alembic_database_url()` |
| `APP_DATABASE_URL` | `ordura_app` | `require_test_app_database_url()` |
| `WORKER_QUEUE_DATABASE_URL` | `ordura_worker_queue` | `require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", "ordura_worker_queue")` |
| `WORKER_PARSE_DATABASE_URL` | `ordura_worker_parse` | `require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", "ordura_worker_parse")` |
| `WORKER_APPLY_DATABASE_URL` | `ordura_worker_apply` | `require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")` |

**قواعد الإعداد الآمن للجلسة (`PowerShell` في الذاكرة فقط):**
- تُحمَّل متغيرات الـ DSN داخل **ذاكرة جلسة PowerShell الحالية فقط** (من مخزن أسرار محلي مشفر مثل `Windows DPAPI` أو إدخال تفاعلي عبر `Read-Host -AsSecureString` يُحوَّل في الذاكرة دون طباعته)، ولا تُكتب مطلقاً في ملفات متتبعة في Git أو سجلات طرفية مشتركة.
- تأكد قبل التشغيل من عدم وجود متغير `DATABASE_URL` أو ملف `.env` محلي يشير إلى المنفذ `5432` أو قاعدة `ordura_dev`، لأن حارس الاستيراد في `tests/conftest.py` يرفض ذلك فوراً (`FAIL-CLOSED`).
- صيغة المتغيرات القياسية باستخدام قيم نائبة غير حقيقية فقط (`Placeholders` — لا تضع كلمات مرور حقيقية في أي وثيقة):

```powershell
# يُضبط في ذاكرة الجلسة الحالية فقط (استبدل القيم النائبة من مخزن الأسرار المحلي المشفر):
$env:ENVIRONMENT = "testing"
$env:ORDURA_ISOLATED_PG_PORT = "15432"
$env:ORDURA_TEST_DB = "ordura_test"

# أزل أي إشارة متبقية لقاعدة التطوير قبل التحميل:
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
Remove-Item Env:ORDURA_BOOTSTRAP_ADMIN_URL -ErrorAction SilentlyContinue

$env:ALEMBIC_DATABASE_URL      = "postgresql+asyncpg://ordura_migrator:<SECRET_MIGRATOR_PW>@127.0.0.1:15432/ordura_test"
$env:APP_DATABASE_URL          = "postgresql+asyncpg://ordura_app:<SECRET_APP_PW>@127.0.0.1:15432/ordura_test"
$env:WORKER_QUEUE_DATABASE_URL = "postgresql+asyncpg://ordura_worker_queue:<SECRET_QUEUE_PW>@127.0.0.1:15432/ordura_test"
$env:WORKER_PARSE_DATABASE_URL = "postgresql+asyncpg://ordura_worker_parse:<SECRET_PARSE_PW>@127.0.0.1:15432/ordura_test"
$env:WORKER_APPLY_DATABASE_URL = "postgresql+asyncpg://ordura_worker_apply:<SECRET_APPLY_PW>@127.0.0.1:15432/ordura_test"
```

---

## 2. ضوابط الأمان وحماية البيانات (`Safety`)

1. **الحظر المطلق على `ordura_dev` والمنفذ `5432` والبيئات الدائمة أو الإنتاجية:**
   - يرفض [`tests/db_guard.py`](../../tests/db_guard.py) الاتصال بأي قاعدة في `FORBIDDEN_DB_NAMES = {"ordura_dev", "postgres", "template0", "template1", ""}` أو أي اسم خارج `ALLOWED_FUNCTIONAL_TEST_DBS = {"ordura_test"}` (حتى لو انتهى بـ `_test`).
   - يرفض المنفذ `5432` دون استثناء (`FORBIDDEN_TEST_PORTS = {5432}`) والمضيفين غير المحليين خارج `ALLOWED_TEST_HOSTS = {"localhost", "127.0.0.1", "::1"}`.
   - **قاعدة إيقاف قطعية:** يُحظر تماماً تشغيل هذه الاختبارات على أي قاعدة بيانات دائمة أو تطويرية أو إنتاجية.
2. **طبقات الحراسة المغلقة الفشل (`tests/db_guard.py` و`require_test_*`):**
   - **قبل الاتصال:** يتحقق `tests/conftest.py` عند الاستيراد وعند `pytest_runtest_setup()` عبر `PER_TEST_REQUIRED_DSNS` و`validate_required_dsn()` من استدعاء الدوال `require_test_app_database_url()` و`require_test_alembic_database_url()` و`require_test_worker_database_url(...)` و`assert_safe_test_db_url(...)`، مع حظر التخطي الصامت وحظر الرجوع الاحتياطي (`Fallback`) إلى `DATABASE_URL` أو `POSTGRES_USER`، وإخفاء تفاصيل الـ DSN في رسائل الخطأ.
   - **بعد الاتصال الحي:** يستدعي `_connect_role_checked()` داخل ملف الحزمة دالة `assert_safe_live_db(...)` للاستعلام الحي عن `current_database()`, `session_user`, `current_user`, `current_setting('port')::int`, و`inet_server_port()`، ويفشل فوراً عند أي عدم تطابق.
   - **عدم استخدام عمليات هدم داخل الحزمة:** لا تنفّذ الاختبارات الثلاثة عشر أبداً `DROP DATABASE`, `CREATE DATABASE`, `DISABLE TRIGGER`, `NO FORCE RLS`, `BYPASSRLS`, أو `session_replication_role`؛ كما أن `assert_destructive_ops_allowed()` معطّلة افتراضياً ما لم يجتمع `ENVIRONMENT=testing` مع `ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true`.
3. **نظافة الأسرار في الوثائق والمستودع:**
   - يُمنع تضمين أي كلمات مرور أو DSNs حقيقية أو مفاتيح أو مخرجات `DPAPI` أو أسرار في الوثائق أو رسائل الالتزام (`Commits`) أو سجلات التنفيذ.
4. **تنبيه البيانات الاصطناعية الملتزم بها (`Committed Synthetic Data`):**
   - تنشئ الاختبارات الوظيفية (`L1-01` .. `L1-06` و`L2-01` .. `L2-06`) عبر معاملات ملتزم بها (`Committed Transactions`) بيانات اصطناعية موسومة بـ `uuid4` في جداول المستأجرين والفروع والشركاء والتكاملات والكتالوج والروابط والأحداث والمهام والطلبات (`_seed_catalog_tenant_fixture` وما يليها)، **ولا تحذف جميع هذه الصفوف بعد انتهاء التشغيل** (بينما تتراجع المسابر السلبية لـ `ordura_migrator` في `L1-05` و`L2-02` عبر `ROLLBACK` دون أثر متبقٍ).
5. **ضرورة الاستعادة النظيفة من القالب `ordura_test_rev006_template` (إجراء `B2`):**
   - نظراً لبقاء الصفوف الاصطناعية الملتزم بها بعد التنفيذ، يجب ضمان بدء جولة البوابة على نسخة نظيفة مُعادة من `ordura_test_rev006_template` (`REV_006`، `24` جدولاً تطبيقياً فارغاً)، وتنفيذ الاستعادة النظيفة الختامية وإيقاف المثيل المعزول بعد الانتهاء وفق الخطوات الموثّقة في [`docs/development/ordura_test_isolated_setup.md`](./ordura_test_isolated_setup.md) (`§6.2`).
   - **تفويض مستقل إلزامي للاستعادة:** عملية استعادة قاعدة البيانات من القالب أو تشغيل/إيقاف خادم PostgreSQL المعزول هي **عملية إدارية منفصلة تماماً عن `pytest` وتتطلب تفويضاً مستقلاً وصريحاً** قبل تنفيذها.

---

## 3. إعداد بيئة Python والاعتماديات (`Python Environment Setup`)

لا تتضمن النسخة النظيفة المستنسخة من المستودع (`Clean Clone`) مجلد `.\venv` (إذ يُستبعد `venv/` عبر [`.gitignore`](../../.gitignore)). لذا يجب إنشاء البيئة الافتراضية وتثبيت الاعتماديات داخل جذر المستودع قبل جمع أو تشغيل أي اختبارات:

> **الفصل الإلزامي بين مواصفة `AGENTS.md` وإصدار بيئة التشغيل الفعلية:** يذكر ملف [`AGENTS.md`](../../AGENTS.md) مواصفة تاريخية (`Python 3.13.1`)، بينما استُخدمت في تشغيلات سابقة بيئة بإصدار فعلي مختلف (`Python 3.13.18`). لا يُفترَض تطابق رقم الإصدار الفرعي (`Patch Version`) تلقائياً؛ بل يجب دائماً استخراج وتسجيل رقم إصدار Python الدقيق من بيئة التشغيل الفعلية المستخدمة في كل جولة تحقق (`.\venv\Scripts\python.exe --version`).

### 3.1 فحص إصدارات Python المثبتة على Windows

تحقق من إصدارات Python المثبتة ومساراتها الفعلية عبر `Python Launcher` على Windows:

```powershell
py -0p
```

تأكد من توفر إصدار متوافق من سلسلة `Python 3.13` قبل إنشاء البيئة الافتراضية.

### 3.2 إنشاء البيئة الافتراضية داخل المستودع النظيف

من جذر المستودع، أنشئ البيئة الافتراضية المحلية `.\venv` باستخدام فرع `Python 3.13`:

```powershell
py -3.13 -m venv .\venv
```

### 3.3 تثبيت الاعتماديات من `requirements.txt`

ثبّت جميع اعتماديات المشروع المعتمدة من [`requirements.txt`](../../requirements.txt) حصراً داخل البيئة الافتراضية الجديدة:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3.4 التحقق من إصدار Python والاعتماديات بعد التثبيت

بعد اكتمال التثبيت (ودون فتح أي اتصال بقاعدة البيانات)، تحقّق من إصدار Python الدقيق في البيئة الفعلية وسلامة الاعتماديات المثبتة وسجّل المخرج ضمن أدلة التشغيل:

```powershell
.\venv\Scripts\python.exe --version
.\venv\Scripts\python.exe -m pytest --version
.\venv\Scripts\python.exe -m alembic --version
.\venv\Scripts\python.exe -m pip check
```

> **تفضيل `.\venv\Scripts\python.exe -m pytest`:** تعتمد كافة أوامر الاختبار في هذا الدليل استدعاء `.\venv\Scripts\python.exe -m pytest` صراحةً بدلاً من الاعتماد على مشغّل `pytest` وحده، لضمان استخدام مفسّر البيئة الافتراضية نفسها (`sys.executable`) في تشغيل الاختبارات وفي استدعاء `alembic check` الفرعي داخل `S0`، وتجنّب أي التباس مع بيئات Python أخرى على النظام.

---

## 4. خطوات التحقق والجمع والتشغيل (`Execution`)

### 4.1 الخطوة 1: التحقق من هوية قاعدة الاختبار قبل التشغيل

قبل تشغيل أي اختبار يكتب بيانات اصطناعية:
1. تحقق من أن مثيل PostgreSQL `18.4` المعزول يعمل على `127.0.0.1:15432` (وليس `5432`)، وأن متغيرات الـ DSN الخمسة مضبوطة في ذاكرة الجلسة وتشير حصراً إلى `127.0.0.1:15432/ordura_test` بأسماء الأدوار الخمسة المطابقة.
2. تحقق من وجود المتغيرات دون طباعة كلماتها السرية (يفحص الأسماء والمنفذ واسم القاعدة فقط):

```powershell
foreach ($var in @("ALEMBIC_DATABASE_URL","APP_DATABASE_URL","WORKER_QUEUE_DATABASE_URL","WORKER_PARSE_DATABASE_URL","WORKER_APPLY_DATABASE_URL")) {
    $val = [Environment]::GetEnvironmentVariable($var, "Process")
    if ([string]::IsNullOrWhiteSpace($val)) {
        Write-Warning "MISSING: $var"
    } else {
        $uri = [Uri]($val -replace '^postgresql\+asyncpg://', 'postgresql://')
        Write-Output ("OK: {0} -> user={1} host={2} port={3} db={4}" -f $var, $uri.UserInfo.Split(':')[0], $uri.Host, $uri.Port, $uri.AbsolutePath.TrimStart('/'))
    }
}
```

3. نفّذ أولاً اختبار الفحص القبلي للقراءة فقط **`S0`** (`0` كتابات على القاعدة) للتحقق الحي من هوية القاعدة (`LiveDbIdentity` عبر الأدوار الخمسة)، و`alembic_version = b2c3d4e5f606`، و`python -m alembic check` (`0` انحراف)، والأدوار الثمانية، والعضويات الثلاث، و`pg_database.datacl`، وتفعيل `ENABLE + FORCE RLS` على الجداول الـ `24`:

```powershell
.\venv\Scripts\python.exe -m pytest -v tests/test_phase3_live_catalog_and_apply_event_gate.py -k "test_live_p3_s0_preflight"
```

> **قاعدة إيقاف:** إذا فشل `S0` لأي سبب، **توقف فوراً ولا تشغّل `L1-*` أو `L2-*`** حتى تُعالَج حالة البيئة أو يُفوَّض إجراء استعادة نظيفة من `ordura_test_rev006_template`.

### 4.2 الخطوة 2: جمع الاختبارات دون تنفيذ (`pytest --collect-only`)

للتحقق من اكتشاف الاختبارات الثلاثة عشر بدقة دون تنفيذها (مع بقاء التزام `conftest.py` بفحص أي متغير DSN موجود في البيئة عند الاستيراد):

```powershell
.\venv\Scripts\python.exe -m pytest --collect-only -q tests/test_phase3_live_catalog_and_apply_event_gate.py
```

المخرج المتوقع: **`13 tests collected`** مطابقةً للجدول أدناه.

### 4.3 فهرس الاختبارات الحية الثلاثة عشر ومتطلبات الـ DSN الدقيقة لكل اختبار

جميع المتطلبات أدناه مسجّلة حرفياً في `tests/conftest.py::PER_TEST_REQUIRED_DSNS` وتُفرض تلقائياً قبل إعداد أي `fixture`:

| # | الرمز | اسم دالة الاختبار الدقيقة | متغيرات الـ DSN المطلوبة (`PER_TEST_REQUIRED_DSNS`) | أثر الكتابة على `ordura_test` |
| :---: | :---: | :--- | :--- | :--- |
| 1 | **`S0`** | `test_live_p3_s0_preflight_rev006_8_roles_datacl_and_force_rls` | `ALEMBIC`, `APP`, `WORKER_QUEUE`, `WORKER_PARSE`, `WORKER_APPLY` | قراءة فقط (`0` كتابات) |
| 2 | **`L1-01`** | `test_live_p3_l1_01_ordura_app_column_grants_and_catalog_services_crud` | `ALEMBIC`, `APP` | يلتزم ببيانات اصطناعية |
| 3 | **`L1-02`** | `test_live_p3_l1_02_force_rls_alpha_beta_isolation_and_8_catalog_routes_rbac` | `APP` | يلتزم ببيانات اصطناعية |
| 4 | **`L1-03`** | `test_live_p3_l1_03_deny_delete_and_protected_columns_sqlstate_42501` | `APP` | يلتزم ببيانات الأساس؛ 21 مسبر رفض تتراجع |
| 5 | **`L1-04`** | `test_live_p3_l1_04_option_a_partial_unique_indexes_and_check_constraints` | `APP` | يلتزم ببيانات اصطناعية |
| 6 | **`L1-05`** | `test_live_p3_l1_05_composite_fks_and_rls_aware_on_delete_restrict` | `ALEMBIC`, `APP`, `WORKER_APPLY` | يلتزم ببيانات الأساس؛ مسابر `ordura_migrator` تتراجع بلا أثر |
| 7 | **`L1-06`** | `test_live_p3_l1_06_worker_apply_select_only_rls_and_parse_queue_42501` | `APP`, `WORKER_QUEUE`, `WORKER_PARSE`, `WORKER_APPLY` | يلتزم ببيانات الأساس؛ مصفوفة الرفض تتراجع |
| 8 | **`L2-01`** | `test_live_p3_l2_01_apply_event_catalog_resolution_semantics_oad01_and_unmapped_store` | `APP`, `WORKER_QUEUE`, `WORKER_PARSE`, `WORKER_APPLY` | يلتزم ببيانات اصطناعية وطلبات |
| 9 | **`L2-02`** | `test_live_p3_l2_02_created_archive_replace_and_rls_aware_append_only_triggers` | `ALEMBIC`, `APP`, `WORKER_QUEUE`, `WORKER_PARSE`, `WORKER_APPLY` | يلتزم بالطلبات؛ مسابر `Append-Only` لـ `ordura_migrator` تتراجع بلا أثر |
| 10 | **`L2-03`** | `test_live_p3_l2_03_duplicate_ignored_and_safe_bump_preserve_menu_item_id_and_hash` | `APP`, `WORKER_QUEUE`, `WORKER_PARSE`, `WORKER_APPLY` | يلتزم ببيانات اصطناعية وطلبات |
| 11 | **`L2-04`** | `test_live_p3_l2_04_idempotency_savepoint_and_deterministic_l3_cas0_rollback` | `APP`, `WORKER_QUEUE`, `WORKER_PARSE`, `WORKER_APPLY` | يلتزم ببيانات اصطناعية؛ `L3 CAS=0` يتراجع بـ `T2` الخارجي |
| 12 | **`L2-05`** | `test_live_p3_l2_05_l1_l2_concurrency_exact_pg_locks_proof_and_zero_deadlocks` | `ALEMBIC`, `APP`, `WORKER_QUEUE`, `WORKER_PARSE`, `WORKER_APPLY` | يلتزم ببيانات تزامن اصطناعية (`NullPool`, `delta_deadlocks == 0`) |
| 13 | **`L2-06`** | `test_live_p3_l2_06_t45_four_layers_60_live_denials_and_parse_raw_zero_catalog` | `ALEMBIC`, `APP`, `WORKER_QUEUE`, `WORKER_PARSE`, `WORKER_APPLY` | يلتزم ببيانات الأساس؛ 60 مسبر رفض `42501` تتراجع |

### 4.4 الخطوة 3: تشغيل الاختبارات الحية الثلاثة عشر صراحةً

لتشغيل الحزمة الحية الكاملة (`13` اختباراً — جميعها تحمل الوسم `@pytest.mark.db_integration`):

```powershell
.\venv\Scripts\python.exe -m pytest -v -rs -m db_integration tests/test_phase3_live_catalog_and_apply_event_gate.py
```

ولتشغيل اختبار واحد محدد عند التشخيص (مع استبدال اسم الدالة من الجدول أعلاه):

```powershell
.\venv\Scripts\python.exe -m pytest -v tests/test_phase3_live_catalog_and_apply_event_gate.py::test_live_p3_l1_05_composite_fks_and_rls_aware_on_delete_restrict
```

### 4.5 الفرق بين الاختبارات `Offline` والاختبارات `Live` (نموذج `Fail-Closed Default-Require`)

| البُعد | الاختبارات `Offline` (`@pytest.mark.structural`) | الاختبارات الحية `Live` (`@pytest.mark.db_integration`) |
| :--- | :--- | :--- |
| **التسجيل في `tests/conftest.py`** | مسجّلة حصراً بالاسم الدقيق لكل دالة في `EXPLICIT_OFFLINE_TESTS_BY_PATH` (بلا استثناء لملفات كاملة) | مسجّلة في `PER_TEST_REQUIRED_DSNS` (أو تخضع افتراضياً لـ `app_db_integration` بـ `APP_DATABASE_URL`) |
| **الحاجة لـ PostgreSQL وDSNs** | **صفر اتصالات DB** وتعمل بعد حذف جميع متغيرات الـ DSN | تتطلب PostgreSQL `18.4` نشطاً على `127.0.0.1:15432 / ordura_test` عند `REV_006` ومتغيرات الـ DSN الدقيقة |
| **حزم Phase 3 Backend Prep المقابلة** | `test_phase3_bp1_catalog_normalization_and_items.py` (`7`) + `test_phase3_bp2_stores_and_mappings.py` (`5`) + `test_phase3_bp3_apply_event_catalog_resolution.py` (`5`) = **`17` اختباراً Offline** (مدمجة في `main` عبر PR #7) | `test_phase3_live_catalog_and_apply_event_gate.py` = **`13` اختباراً حياً** (مدمجة في `main` عبر PR #8) |
| **نطاق التحقق** | منطق التطبيع، المخططات، `ASGI`، توليد SQL، جرد OpenAPI، نقاء AST، وبصمات الملفات المجمدة | صلاحيات PostgreSQL الحقيقية (`relacl`/`attacl`/`datacl`)، `FORCE RLS`، الفهارس والقيود المركبة، `ON DELETE RESTRICT`، `Append-Only`، `T2`/`SAVEPOINT`/`CAS=0`، وأقفال `pg_locks` بـ `0` `deadlocks` |
| **ملاحظة حول `PoC`** | — | اختبارات `tests/poc/test_phase05_poc_gate.py` لها نطاق مستقل (`@pytest.mark.poc_db_integration` و`ORDURA_POC_DATABASE_URL` على `ordura_poc_test`) ولا تُخلَط بـ `ordura_test` |

**الأمر الموحّد لتشغيل جميع اختبارات `Offline` (`200` دالة أساسية — بما فيها الـ `34` غير الموسومة بـ `@pytest.mark.structural`):**

```powershell
.\venv\Scripts\python.exe scripts/run_offline_tests.py
```

- يقرأ القائمة من `tests/conftest.py::EXPLICIT_OFFLINE_TESTS_BY_PATH` مباشرةً، ويرفض أعلام التصفية الجزئية (`-k`, `-m`, مسارات اختبار)، ويتحقق من عدم تهيئة محرك قاعدة البيانات، ويعمل بنجاح حتى عند وجود ملف `.env` مخصّص لـ `ordura_dev:5432`.
- لا تستخدم `pytest -m structural` باعتباره المجموعة الكاملة لأن `34` اختباراً `Offline` لا تحمل ذلك الوسم.

### 4.6 قراءة النتائج والتعامل مع الفشل

- **نتيجة الاجتياز الكاملة:** يجب أن ينتهي التشغيل بـ **`13 passed`** مع **`0 failed` و`0 errors` و`0 skipped`**. أي اختبار في حالة `ERROR` أو `SKIPPED` يُعد فشلاً للبوابة لأن التخطي الصامت محظور بموجب `F-14`.
- **تصنيف الأعطال وإجراء التعامل معها:**
  1. **فشل `FAIL-CLOSED DB GUARD` أو `F-14` قبل تنفيذ الاختبار:** يعني غياب أحد متغيرات الـ DSN الخمسة، أو خطأ اسم الدور، أو الإشارة إلى المنفذ `5432` أو `ordura_dev`، أو بقاء متغير متعارض في `.env` / البيئة. **الإجراء:** راجع أسماء المتغيرات والمنفذ والقاعدة (دون طباعة كلمات المرور) وصحّح جلسة PowerShell.
  2. **فشل `S0` (`Preflight`):** يعني أن `ordura_test` ليست على `REV_006` (`b2c3d4e5f606`)، أو يوجد انحراف في `alembic check`، أو خلل في الأدوار الثمانية/العضويات الثلاث/`datacl`/تفعيل `FORCE RLS` على الجداول الـ `24`. **الإجراء:** أوقف التنفيذ فوراً ولا تشغّل بقية الحزمة؛ اطلب تفويضاً مستقلاً لفحص القاعدة أو استعادتها من `ordura_test_rev006_template`.
  3. **فشل أحد اختبارات `L1-*` أو `L2-*` (تأكيد منطقي أو `SQLSTATE` مثل `42501` / `23505` / `23503` / `23514` / `P0001` / `40P01`):** **الإجراء:** سجّل اسم الدالة الفاشلة ورسالة الفشل ورمز `SQLSTATE` بدقة؛ لا تُعدّل الترحيلات المجمدة أو `tests/db_guard.py` ولا تُضعف التأكيدات؛ وتذكّر أن الصفوف الاصطناعية الملتزم بها من التشغيل الفاشل تبقى في `ordura_test` وتتطلب استعادة نظيفة مفوَّضة قبل إعادة تشغيل بوابة كاملة.
  4. **فشل تزامن أو مهلة في `L2-05`:** تأكد من عدم وجود جلسات مفتوحة أو عمليات متنافسة أخرى على `ordura_test:15432` (إذ يتحقق `L2-05` من `NullPool`، وأقفال `hashtextextended(ordering_key, 0)` في `pg_locks`، وبقاء `delta_deadlocks == 0`).

### 4.7 تنظيف جلسة التشغيل والاستعادة النظيفة (`B2` — بتفويض مستقل)

1. **تنظيف ذاكرة جلسة PowerShell فوراً بعد انتهاء التشغيل:**

```powershell
foreach ($var in @("ALEMBIC_DATABASE_URL","APP_DATABASE_URL","WORKER_QUEUE_DATABASE_URL","WORKER_PARSE_DATABASE_URL","WORKER_APPLY_DATABASE_URL")) {
    Remove-Item "Env:$var" -ErrorAction SilentlyContinue
}
```

2. **الاستعادة النظيفة لقاعدة الاختبار (`Final Clean Restore REV_006` — انظر [`ordura_test_isolated_setup.md`](./ordura_test_isolated_setup.md) `§6.2`):**
   - استعادة `ordura_test` من القالب `ordura_test_rev006_template` (وإعادة إحكام `Database ACL`، والتحقق من خلو الجداول الـ `24` وبقاء القالب دون تغيير، وإيقاف مثيل PostgreSQL المعزول وتحرير المنفذ `127.0.0.1:15432`) هي **عملية منفصلة تماماً عن تشغيل `pytest` وتتطلب تفويضاً مستقلاً وصريحاً** في كل مرة، ولا تُنفَّذ تلقائياً أو ضمنياً دون إذن.
