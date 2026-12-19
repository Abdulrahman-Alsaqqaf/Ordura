# دليل إنشاء وتهيئة واستعادة قاعدة الاختبار المعزولة (`ordura_test @ 127.0.0.1:15432`)

> **التوصيف الرسمي للمنصة:** **منصة سحابية متعددة المستأجرين (`Multi-Tenant Cloud-Based Platform`)**\
> **النطاق:** الدليل التشغيلي المرجعي الوحيد لبناء مثيل PostgreSQL `18.4` المعزول على `127.0.0.1:15432`، وإنشاء قاعدة `ordura_test` حتى **`REV_006 = b2c3d4e5f606`** بالأدوار الثمانية والعضويات الثلاث و`FORCE RLS`، وبناء قالب **`ordura_test_rev006_template`**، وتنفيذ الاستعادة النظيفة الآمنة — مستخرَج مباشرةً من شيفرة المستودع دون أي مراجع خارجية غير موجودة في Git.\
> **المرجعيات المصدرية داخل المستودع:** [`alembic/env.py`](../../alembic/env.py) · [`alembic/versions/`](../../alembic/versions/) (`001–006`) · [`scripts/bootstrap_db_roles.py`](../../scripts/bootstrap_db_roles.py) · [`scripts/inspect_bpm_backfill.py`](../../scripts/inspect_bpm_backfill.py) · [`tests/db_guard.py`](../../tests/db_guard.py) · [`tests/conftest.py`](../../tests/conftest.py) · [`tests/test_phase3_live_catalog_and_apply_event_gate.py`](../../tests/test_phase3_live_catalog_and_apply_event_gate.py) (`S0`)
>
> **عزل صارم:** يستهدف هذا الدليل **حصراً** المنفذ المعزول **`127.0.0.1:15432`** وقاعدة **`ordura_test`** (`ENVIRONMENT=testing`). يُمنع قطعياً توجيه أي خطوة هنا إلى `ordura_dev` أو المنفذ **`5432`** أو أي قاعدة دائمة/إنتاجية.

---

## 1. الفرق بين `ordura_dev:5432` و`ordura_test:15432` ومجموعة `Offline`

| البُعد | `Offline` (`200` دالة) | التطوير المحلي (`ordura_dev`) | الاختبار المعزول (`ordura_test`) |
| :--- | :--- | :--- | :--- |
| **الحاجة إلى PostgreSQL** | **صفر** (لا يتصل بأي قاعدة) | PostgreSQL `18.4` على **`127.0.0.1:5432`** | مثيل PostgreSQL `18.4` مستقل على **`127.0.0.1:15432`** |
| **متغير `ENVIRONMENT`** | `testing` (يضبطه المشغّل تلقائياً) | `development` | `testing` |
| **ملف `.env` على القرص** | يُتجاهَل تلقائياً في وضع `testing` | مسموح ومخصّص لـ `ordura_dev:5432` فقط | **يُحظر** وضع بيانات `ordura_test:15432` في `.env` (تُحمّل في ذاكرة PowerShell فقط) |
| **الحارس البرمجي** | `_StrictOfflineGatePlugin` + `F-14` | [`scripts/dev_db_guard.py`](../../scripts/dev_db_guard.py) | [`tests/db_guard.py`](../../tests/db_guard.py) (`scope="functional"`) |
| **أداة التهيئة** | غير مطلوبة | [`docs/development/ordura_dev_bootstrap_and_seed.md`](./ordura_dev_bootstrap_and_seed.md) | **هذا الدليل** + [`phase3_live_postgresql_test_runbook.md`](./phase3_live_postgresql_test_runbook.md) |
| **الأمر القياسي** | `python scripts/run_offline_tests.py` | `uvicorn` / `python -m backend.app.workers` | `pytest -m db_integration ...` (بتفويض حي) |

*(ملاحظة: اختبارات `tests/poc/test_phase05_poc_gate.py` لها نطاق منفصل `scope="poc"` وقاعدة `ordura_poc_test` على `127.0.0.1:15432` عبر `ORDURA_POC_DATABASE_URL` ولا تُخلَط مع `ordura_test`.)*

---

## 2. المتطلبات الأساسية (`Prerequisites`)

- **Windows 11 Pro** (تشغيل محلي مباشر `Bare-Metal` بلا Docker).
- **PostgreSQL `18.4`** مثبّت محلياً (`initdb.exe`, `pg_ctl.exe`, `psql.exe` في `PATH` أو ضمن `C:\Program Files\PostgreSQL\18\bin`).
- **Python `3.13.x`** داخل بيئة افتراضية (انظر القسم `3` من [`phase3_live_postgresql_test_runbook.md`](./phase3_live_postgresql_test_runbook.md)).
- تأكد من أن المنفذ **`127.0.0.1:15432`** متاح وغير مستخدم قبل تشغيل المثيل المعزول (يرفض `tests/db_guard.py::assert_isolated_port_available` أي تعارض أو استبعاد من النظام، ويرفض المنفذ `5432` بلا استثناء).
- اختر مسار **`PGDATA` خارج المستودع تماماً** (مثال: `C:\ordura_isolated_pg18_15432\data`) حتى لا تُحفظ أي ملفات بيانات داخل Git.

---

## 3. تهيئة وتشغيل مثيل PostgreSQL `18.4` المعزول على `127.0.0.1:15432`

> **تنبيه أمان:** لا تعدّل أو توقف خدمة PostgreSQL المحلية على المنفذ `5432`. جميع الأوامر التالية تنشئ مثيلاً مستقلاً تماماً ومربوطاً حصراً بـ `127.0.0.1:15432`.

```powershell
$pgBin   = "C:\Program Files\PostgreSQL\18\bin"
$pgData  = "C:\ordura_isolated_pg18_15432\data"
$pgLog   = "C:\ordura_isolated_pg18_15432\pg15432.log"

# 1. التحقق من خلو المنفذ 127.0.0.1:15432 (يُفشل إذا كان محجوزاً)
.\venv\Scripts\python.exe -c "from tests.db_guard import assert_isolated_port_available; print(assert_isolated_port_available(15432, host='127.0.0.1'))"

# 2. تهيئة عنقود بيانات مستقل (مرة واحدة فقط) مع مطالبة بكلمة مرور postgres في الذاكرة
New-Item -ItemType Directory -Force -Path (Split-Path $pgData) | Out-Null
& "$pgBin\initdb.exe" -D $pgData -U postgres --auth=scram-sha-256 --pwprompt --encoding=UTF8 --locale=C

# 3. تثبيت الاستماع على 127.0.0.1:15432 حصراً
Add-Content -Path (Join-Path $pgData "postgresql.conf") -Value @"
listen_addresses = '127.0.0.1'
port = 15432
password_encryption = scram-sha-256
"@

# 4. تشغيل المثيل المعزول
& "$pgBin\pg_ctl.exe" -D $pgData -l $pgLog start
```

---

## 4. إنشاء قاعدة `ordura_test` وتسلسل تطبيق الترحيلات `001 → 006`

يتطلب التسلسل أدناه احترام الحراس المغلقة الفشل في الشيفرة الفعلية بدقة (بلا أي تعديل على [`alembic/env.py`](../../alembic/env.py) أو الترحيلات المجمدة `001–006`):

1. **`alembic/env.py` (`F-08`):** يقرأ `ALEMBIC_DATABASE_URL` من `os.environ` حصراً ويشترط `session_user = current_user = 'ordura_migrator'`.
2. **`Migration 001` (`314d8a6057e6`):** ينفّذ `GRANT ordura_app TO CURRENT_USER` (السطر `203`)، لذا يحتاج `ordura_migrator` مؤقتاً عضوية `ADMIN TRUE` (`INHERIT FALSE, SET FALSE`) على `ordura_app` قبل `001` فقط.
3. **`scripts/bootstrap_db_roles.py`:** يشترط وجود `alembic_version = '314d8a6057e6'` (`REV_001`) مسبقاً، ويُنشئ الأدوار الثمانية (`5 LOGIN + 3 NOLOGIN`) ويسلّم ملكية `SCHEMA public` وكائنات المرحلة 1 لـ `ordura_migrator` وينظّف عضوية `ordura_app` المؤقتة.
4. **`Migration 002` (`7a8b9c0d1e02`):** يشترط في حارسه (`L155–L185`) وجود **عضويتين فقط بالضبط** على `ordura_migrator` هما `ordura_definer_order_core` و`ordura_definer_releaser`؛ لذلك يجب سحب عضوية `ordura_definer_auth` مؤقتاً قبل `002`!
5. **`Migration 006` (`b2c3d4e5f606`):** يشترط وجود `ordura_definer_auth` وعضويته `SET`-only إلى `ordura_migrator`؛ لذلك نعيد تفعيلها بعد `005` عبر `scripts/bootstrap_db_roles.py --sync-definer-roles`.

### 4.1 ضبط متغيرات الجلسة في ذاكرة PowerShell فقط (بلا ملف `.env` وبلا أسرار في سجل الأوامر)

> **تنبيه أمني:** نفّذ جميع خطوات إعداد `ordura_test` داخل **جلسة PowerShell مؤقتة ومستقلة** تُغلَق فور الانتهاء. يُمنع كتابة أي كلمة مرور فعلية أو DSN يحتوي على كلمة مرور مباشرةً داخل أوامر PowerShell أو ملفات الأوامر حتى لا تُحفظ في سجل `PSReadLine`.

```powershell
# يُنصح بتعطيل حفظ سجل الأوامر داخل هذه الجلسة المؤقتة فقط:
Set-PSReadLineOption -HistorySaveStyle SaveNothing

$env:ENVIRONMENT = "testing"
$env:ORDURA_ISOLATED_PG_PORT = "15432"
$env:ORDURA_TEST_DB = "ordura_test"

# دالة محلية لقراءة الأسرار تفاعلياً دون إظهارها أو تسجيلها في سجل PowerShell
# (يمكن أيضاً جلبها من مخزن أسرار مشفّر خارج Git مثل Windows DPAPI).
function Read-OrduraSecret([string]$Prompt) {
    $sec = Read-Host -Prompt $Prompt -AsSecureString
    try {
        return [System.Net.NetworkCredential]::new('', $sec).Password
    } finally {
        $sec.Dispose()
    }
}

$adminPw = Read-OrduraSecret "postgres admin password (127.0.0.1:15432)"
$env:ORDURA_MIGRATOR_PASSWORD     = Read-OrduraSecret "ordura_migrator password"
$env:ORDURA_APP_PASSWORD          = Read-OrduraSecret "ordura_app password"
$env:ORDURA_WORKER_QUEUE_PASSWORD = Read-OrduraSecret "ordura_worker_queue password"
$env:ORDURA_WORKER_PARSE_PASSWORD = Read-OrduraSecret "ordura_worker_parse password"
$env:ORDURA_WORKER_APPLY_PASSWORD = Read-OrduraSecret "ordura_worker_apply password"

# تجميع الـ DSNs في الذاكرة مع ترميز المحارف الخاصة، دون كتابة أي سر كنص صريح داخل الأمر:
$env:ORDURA_BOOTSTRAP_ADMIN_URL = "postgresql://postgres:$([System.Uri]::EscapeDataString($adminPw))@127.0.0.1:15432/ordura_test"
$env:ALEMBIC_DATABASE_URL       = "postgresql+asyncpg://ordura_migrator:$([System.Uri]::EscapeDataString($env:ORDURA_MIGRATOR_PASSWORD))@127.0.0.1:15432/ordura_test"
Remove-Variable adminPw -ErrorAction SilentlyContinue
```

*(لا يُكتب أي متغير من متغيرات `ordura_test` في ملف `.env` أو في متغيرات البيئة الدائمة للنظام.)*

### 4.2 الخطوة A: إنشاء `ordura_test` وتجهيز `ordura_migrator` و`ordura_app` لما قبل `Migration 001`

اتصل بحساب `postgres` الإداري على `127.0.0.1:15432` عبر `psql.exe`:

```sql
-- على قاعدة postgres:
CREATE DATABASE ordura_test ENCODING 'UTF8';
```

ثم اتصل بقاعدة **`ordura_test`** على المنفذ **`15432`** عبر `psql.exe` وأنشئ الدورين **دون** تمرير كلمات مرور داخل أوامر SQL حتى لا تُسجَّل في سجل `psql` أو سجلات الخادم:

```sql
CREATE ROLE ordura_migrator WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT NOREPLICATION;
CREATE ROLE ordura_app      WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT NOREPLICATION;

ALTER SCHEMA public OWNER TO ordura_migrator;
GRANT CONNECT ON DATABASE ordura_test TO ordura_migrator, ordura_app;
-- عضوية مؤقتة حصرية لسطر 203 في Migration 001 المجمدة (يسحبها bootstrap_db_roles.py بعد 001 مباشرة):
GRANT ordura_app TO ordura_migrator WITH INHERIT FALSE, SET FALSE, ADMIN TRUE;
```

بعد ذلك، داخل جلسة `psql` التفاعلية نفسها، عيّن كلمتي المرور باستخدام أمر `\password` التفاعلي (يطلب كلمة المرور بشكل مخفي ويرسل مُحقِّق `SCRAM-SHA-256` مُشتقّاً على طرف العميل دون حفظ النص الصريح في سجل `psql` أو السجلات النصية)، مع مطابقة القيمتين اللتين أُدخلتا في القسم `4.1` لـ `ORDURA_MIGRATOR_PASSWORD` و`ORDURA_APP_PASSWORD`:

```sql
\password ordura_migrator
\password ordura_app
```

### 4.3 الخطوة B: تطبيق `Migration 001` (`314d8a6057e6`) ثم `bootstrap_db_roles.py`

```powershell
# 1. تطبيق Migration 001 فقط بدور ordura_migrator
.\venv\Scripts\python.exe -m alembic upgrade 314d8a6057e6

# 2. تشغيل Bootstrap Path A عند REV_001 (ينشئ الأدوار الثمانية وينقل الملكية ويسحب عضوية ordura_app المؤقتة)
.\venv\Scripts\python.exe scripts/bootstrap_db_roles.py
```

### 4.4 الخطوة C: سحب مؤقت لعضوية `ordura_definer_auth` وتطبيق `002 → 005`

نظراً لأن حارس `Migration 002` المجمدة يرفض أي عضوية ثالثة غير `(ordura_definer_order_core, ordura_definer_releaser)`، نفّذ كـ `postgres` على `127.0.0.1:15432/ordura_test`:

```sql
REVOKE ordura_definer_auth FROM ordura_migrator;
```

ثم نفّذ الترحيلات المتتابعة بدور `ordura_migrator` (التحقق بـ `scripts/inspect_bpm_backfill.py` اختياري إذا كانت `ordura_test` فارغة، وإلزامي قبل `003` إذا وُجدت بيانات):

```powershell
.\venv\Scripts\python.exe -m alembic upgrade 7a8b9c0d1e02   # Migration 002
.\venv\Scripts\python.exe -m alembic upgrade 8b9c0d1e2f03   # Migration 003
.\venv\Scripts\python.exe -m alembic upgrade 9c0d1e2f3a04   # Migration 004
.\venv\Scripts\python.exe -m alembic upgrade a1b2c3d4e505   # Migration 005
```

### 4.5 الخطوة D: إعادة تفعيل عضوية `ordura_definer_auth` وتطبيق `Migration 006` (`b2c3d4e5f606`)

```powershell
# 1. إعادة تفعيل وضبط ordura_definer_auth وعضويته SET-only الحصرية (مسموح عند REV_002..REV_006)
.\venv\Scripts\python.exe scripts/bootstrap_db_roles.py --sync-definer-roles

# 2. تطبيق Migration 006 (REV_006)
.\venv\Scripts\python.exe -m alembic upgrade b2c3d4e5f606
```

### 4.6 الخطوة E: إحكام `pg_database.datacl` لمطابقة بوابة `S0`

اتصل كـ `postgres` على `127.0.0.1:15432/ordura_test` ونفّذ (دون `WITH GRANT OPTION`، ودون أي صلاحية لـ `PUBLIC` أو `CREATE` لغير المالك):

```sql
REVOKE ALL ON DATABASE ordura_test FROM PUBLIC;
REVOKE ALL ON DATABASE ordura_test FROM
    ordura_migrator, ordura_app, ordura_worker_queue, ordura_worker_parse,
    ordura_worker_apply, ordura_definer_order_core, ordura_definer_releaser,
    ordura_definer_auth;

GRANT CONNECT ON DATABASE ordura_test TO
    ordura_migrator, ordura_app, ordura_worker_queue, ordura_worker_parse, ordura_worker_apply;

GRANT TEMPORARY ON DATABASE ordura_test TO
    ordura_app, ordura_worker_queue, ordura_worker_apply;
```

---

## 5. التحقق من `REV_006` والأدوار و`FORCE RLS`

1. **التحقق من `alembic current` و`alembic check`:**

```powershell
.\venv\Scripts\python.exe -m alembic current   # المتوقع: b2c3d4e5f606 (head)
.\venv\Scripts\python.exe -m alembic check     # المتوقع: No new upgrade operations detected.
```

2. **قائمة التحقق المتوقعة (يُتحقّق منها آلياً عبر اختبار القراءة فقط `S0`):**
   - `alembic_version = b2c3d4e5f606` (`REV_006`)، وصفر صفوف في كافة الجداول التطبيقية الـ **`24`**.
   - ملكية **`25/25`** كائناً (`24` جدولاً تطبيقياً + `alembic_version`) لـ `ordura_migrator`.
   - `ENABLE + FORCE RLS` مفعّل على **`24/24`** جدولاً تطبيقياً.
   - **الأدوار الـ `8`** بالضبط (`5 LOGIN`: `ordura_migrator`, `ordura_app`, `ordura_worker_{queue,parse,apply}`؛ `3 NOLOGIN`: `ordura_definer_{order_core,releaser,auth}`) مع تعطيل `rolsuper`, `rolinherit`, `rolcreaterole`, `rolcreatedb`, `rolbypassrls`, `rolreplication`.
   - **العضويات الـ `3`** فقط في `pg_auth_members`: الأدوار الثلاثة `ordura_definer_*` ممنوحة لـ `ordura_migrator` بوضع `INHERIT FALSE, SET TRUE, ADMIN FALSE`.
   - `pg_database.datacl`: صفر صلاحيات لـ `PUBLIC`، صفر `CREATE` لغير المالك، `CONNECT` للأدوار الخمسة، `TEMPORARY` للأدوار الثلاثة (`ordura_app`, `ordura_worker_queue`, `ordura_worker_apply`).

3. **تشغيل فحص `S0` للقراءة فقط (`0` كتابات على القاعدة — يتطلب تفويضاً لاختبار حي):**
   راجع خطوات ضبط متغيرات الـ DSN الخمسة وأمر تشغيل `test_live_p3_s0_preflight` في [`docs/development/phase3_live_postgresql_test_runbook.md`](./phase3_live_postgresql_test_runbook.md).

---

## 6. إنشاء واستعادة القالب `ordura_test_rev006_template`

### 6.1 إنشاء القالب النظيف (مرة واحدة بعد تحقق `S0` وخلو الجداول الـ `24`)

كـ `postgres` على قاعدة **`postgres`** (`127.0.0.1:15432`):

```sql
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = 'ordura_test' AND pid <> pg_backend_pid();

CREATE DATABASE ordura_test_rev006_template WITH TEMPLATE ordura_test ENCODING 'UTF8';
ALTER DATABASE ordura_test_rev006_template WITH ALLOW_CONNECTIONS false IS_TEMPLATE true;
```

*(لا تُعدّل القالب ولا تتصل به بعد إنشائه؛ يبقى خط أساس نظيفاً لعمليات الاستعادة.)*

### 6.2 الاستعادة الآمنة (`Final Clean Restore` — تتطلب تفويضاً مستقلاً وصريحاً)

بعد أي تشغيل حي يترك صفوفاً اصطناعية في `ordura_test`، تُستعاد القاعدة النظيفة كـ `postgres` على قاعدة **`postgres`** (`127.0.0.1:15432`):

1. **إنهاء الاتصالات وإعادة الإنشاء من القالب:**

```sql
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = 'ordura_test' AND pid <> pg_backend_pid();

DROP DATABASE IF EXISTS ordura_test WITH (FORCE);
CREATE DATABASE ordura_test WITH TEMPLATE ordura_test_rev006_template ENCODING 'UTF8';
```

2. **إعادة إحكام `pg_database.datacl` على `ordura_test` الجديدة** (مهم: `CREATE DATABASE ... WITH TEMPLATE` لا ينسخ صلاحيات مستوى قاعدة البيانات نفسها — أعد تنفيذ أوامر القسم `4.6`).
3. **إعادة التحقق** من `alembic current`, `alembic check`, خلو الجداول الـ `24`, و`S0`.
4. **إيقاف المثيل المعزول وتنظيف كامل متغيرات جلسة PowerShell (ثم إغلاق الجلسة المؤقتة):**

```powershell
& "$pgBin\pg_ctl.exe" -D $pgData stop -m fast

foreach ($var in @(
    "ENVIRONMENT","DEBUG",
    "ORDURA_ISOLATED_PG_PORT","ORDURA_TEST_DB","POSTGRES_DB","POSTGRES_PORT",
    "DATABASE_URL","ORDURA_TEST_DATABASE_URL","ORDURA_POC_DATABASE_URL",
    "ORDURA_BOOTSTRAP_ADMIN_URL","ORDURA_MIGRATOR_PASSWORD","ORDURA_APP_PASSWORD",
    "ORDURA_WORKER_QUEUE_PASSWORD","ORDURA_WORKER_PARSE_PASSWORD","ORDURA_WORKER_APPLY_PASSWORD",
    "ALEMBIC_DATABASE_URL","APP_DATABASE_URL","WORKER_QUEUE_DATABASE_URL",
    "WORKER_PARSE_DATABASE_URL","WORKER_APPLY_DATABASE_URL",
    "ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS","ORDURA_ALLOW_SLICE4_003_TESTS"
)) {
    Remove-Item "Env:$var" -ErrorAction SilentlyContinue
}

# تنظيف أي متغيرات نصية مؤقتة استُخدمت داخل هذه الجلسة وإزالة الدالة المساعدة:
Remove-Variable adminPw,pgBin,pgData,pgLog -ErrorAction SilentlyContinue
Remove-Item Function:\Read-OrduraSecret -ErrorAction SilentlyContinue
```

> **ممارسة مُوصى بها:** يجب تنفيذ إعداد قاعدة الاختبار وتشغيلها داخل **جلسة PowerShell مؤقتة** تُغلَق بالكامل فور الانتهاء من خطوات التنظيف أعلاه، لضمان عدم تسرب أي متغيرات اختبار أو أسرار أو إعدادات منفذ `15432` إلى أوامر التطوير اللاحقة.

---

## 7. القيود الإلزامية قبل أي اختبار حي

- **ممنوع** الاتصال بـ `ordura_dev` أو المنفذ **`5432`** أو أي قاعدة إنتاجية.
- **ممنوع** وضع كلمات مرور أو DSNs حقيقية داخل `.env` أو أي ملف متتبّع في Git أو سجلات طرفية مشتركة.
- **ممنوع** تعديل الترحيلات المجمدة `001–006` أو `alembic/env.py` أو `tests/db_guard.py` أو `ordura_test_rev006_template`.
- **ممنوع** تشغيل الاختبارات الهدّامة أو التاريخية عشوائياً (`tests/test_phase1_slice4_migration_003.py` مع `ORDURA_ALLOW_SLICE4_003_TESTS=1`، أو الاختبارات الحية الـ `10` في `tests/test_phase2_slice1_migration_004.py` مع `ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS=true`).
- **ممنوع** تخطي الاستعادة النظيفة بعد تشغيل اختبارات تلتزم ببيانات اصطناعية (`L1-01..L2-06`)؛ ويجب أخذ **تفويض مستقل وصريح** قبل أي استعادة أو حذف/إعادة إنشاء قاعدة بيانات.
- لتشغيل مجموعة الـ **`200`** اختبار `Offline` (بلا PostgreSQL إطلاقاً، حتى مع وجود `.env` لـ `ordura_dev`): استخدم الأمر الموحّد `python scripts/run_offline_tests.py`.
