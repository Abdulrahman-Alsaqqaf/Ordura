# تجهيز نشر ORDURA على Render وSupabase

## 1. تهيئة Supabase وترحيل قاعدة جديدة

استخدم مشروع `ordura-prod` في Frankfurt، بمعرّف `wkelgjokinaypkwumbyh`. افتح **SQL Editor → New query** بحساب `postgres`، وشغّل [supabase_preflight.sql](../../scripts/supabase_preflight.sql). النتيجة المتوقعة PostgreSQL 17، والحساب `postgres` مالك قاعدة `postgres`، ومالك `public` أول مرة `pg_database_owner`، وOID 10 للدور `supabase_admin`. هذه السكربتات تخص مشروع ORDURA بجدول `public` فارغ عند البدء. لا تشغّلها على مشروع مشترك.

اضبط متغير Alembic مرة واحدة في PowerShell من جذر المستودع. أدخل كلمة مرور المهاجر بعد ترميزها للـ URL. استخدم نفس كلمة المرور في الخطوة الأولى.

```powershell
$env:ALEMBIC_DATABASE_URL = 'postgresql+asyncpg://ordura_migrator.wkelgjokinaypkwumbyh:REPLACE_WITH_MIGRATOR_PASSWORD_URL_ENCODED@aws-0-eu-central-1.pooler.supabase.com:5432/postgres?ssl=require'
```

نفّذ كل مرحلة بالترتيب. توقف عند أي خطأ وافحص `python -m alembic -n supabase current` واختبار SQL للقراءة فقط. عند إعادة فتح PowerShell اضبط متغير الاتصال مجددًا.

1. في **SQL Editor**، شغّل [supabase_step1_bootstrap_roles.sql](../../scripts/supabase_step1_bootstrap_roles.sql) بعد استبدال كلمات المرور الخمس بقيم قوية مختلفة. ينشئ أدوار LOGIN، وينقل ملكية `public` إلى المهاجر، ويزيل وصول أدوار Supabase العامة للمخطط المخصص، ويمنح عضوية ADMIN مؤقتة من `ordura_app` للمهاجر. خزّن كلمات المرور في مدير أسرار وتعامل مع سجل SQL Editor على أنه حساس. ثم في PowerShell:
   ```powershell
   python -m alembic -n supabase upgrade 314d8a6057e6
   ```
2. في **SQL Editor**، شغّل [supabase_step2_post_001_cleanup.sql](../../scripts/supabase_step2_post_001_cleanup.sql). يشترط الإصدار `001`، وينظف العضوية المؤقتة بمنحها التابعة، ويجهّز دورَي SECURITY DEFINER لطابور الاستيعاب والطلبات. ثم:
   ```powershell
   python -m alembic -n supabase upgrade 7a8b9c0d1e02
   ```
3. راجع خرائط الفروع بعد `002` وفق [بوابة التحقق من الخرائط](ordura_dev_bootstrap_and_seed.md). القاعدة الجديدة تبدأ دون سجلات خرائط للتصحيح. شغّل `003` بأمر مستقل، ثم أكمل إلى `005`:
   ```powershell
   python -m alembic -n supabase upgrade 8b9c0d1e2f03
   python -m alembic -n supabase upgrade a1b2c3d4e505
   ```
4. في **SQL Editor**، شغّل [supabase_step3_auth_definer.sql](../../scripts/supabase_step3_auth_definer.sql). يشترط الإصدار `005`، ويضيف دور المصادقة NOLOGIN. ثم شغّل:
   ```powershell
   python -m alembic -n supabase upgrade head
   python -m alembic -n supabase current
   Remove-Item Env:ALEMBIC_DATABASE_URL
   ```
   الرأس المتوقع `c9d01b221313` (`013`).

### تدقيق توافق الترحيلات

| الترحيلات | ما يتطلبه PostgreSQL 17 المُدار |
| --- | --- |
| `001` | يحتاج دور `ordura_app` مسبقًا حتى لا يدخل فرع إنشائه المحلي، ويحتاج ADMIN مؤقتًا للمهاجر كي ينجح `GRANT ordura_app TO CURRENT_USER`. تزيل الخطوة 2 المنحة وما يتبعها. |
| `002` | يفحص ملكية `public` والأدوار وعضوياتها. الاستثناء يعمل في بروفايل Supabase فقط ويقبل منحة ADMIN غير موروثة ولا تمنح SET إلى `postgres` من `supabase_admin` ذي OID 10. يمنح المهاجر دورين من نوع SET فقط لإنشاء الدوال ثم يسحب صلاحية CREATE المؤقتة من الدورين. |
| `003` | يحتاج مراجعة بيانات الخرائط التي تركها `002` قبل متابعة السلسلة. |
| `004–005` | تشترط ملكية المخطط وخصائص الأدوار. `004` يتحقق من عضوية SET الموجودة. هذان الترحيلان لا يرفضان المنحة الإدارية التلقائية المحددة دون سبب جديد. |
| `006` | يحتاج دور `ordura_definer_auth` بصلاحية SET فقط للمهاجر. حارس العضويات يقبل نفس الاستثناء المحدد لهذا الدور فقط. |
| `007–013` | تعتمد على ملكية الكائنات والمخطط وامتيازات المهاجر الحالية. لا يوجد `CREATE EXTENSION` في السلسلة. توليد UUID يستخدم `gen_random_uuid()` المدمجة. |

يستخدم `-n supabase` ملف Alembic البديل ويفحص هوية جلسة PostgreSQL وخصائص دور المهاجر قبل الترحيل. يحتفظ المسار المحلي بحراسه السابقة. سكربتا 2 و3 قابلان لإعادة التشغيل قبل الترحيل التالي، ويوقفان التنفيذ عند اختلاف النسخة المتوقعة. [منح منشئ الدور في PostgreSQL 17](https://www.postgresql.org/docs/17/role-attributes.html) · [أدوار Supabase](https://supabase.com/docs/guides/database/postgres/roles-superuser)

### تهيئة أول مطعم بعد الترحيلات

شغّل `python -m scripts.seed_supabase_onboarding` من جذر المشروع باستخدام `APP_DATABASE_URL` الخاص بدور التطبيق و`ORDURA_ONBOARD_PROJECT=wkelgjokinaypkwumbyh`. اضبط القيم التالية في البيئة المحلية، واستبدل كل placeholder قبل التشغيل.

| المتغير | القيمة |
| --- | --- |
| `ORDURA_TENANT_NAME`, `ORDURA_TENANT_SLUG` | `REPLACE_WITH_TENANT_NAME`, `REPLACE_WITH_TENANT_SLUG` |
| `ORDURA_BRANCH_NAME`, `ORDURA_BRANCH_CODE`, `ORDURA_BRANCH_CITY` | `REPLACE_WITH_BRANCH_NAME`, `REPLACE_WITH_BRANCH_CODE`, `REPLACE_WITH_BRANCH_CITY` |
| `ORDURA_ADMIN_EMAIL`, `ORDURA_ADMIN_NAME` | `REPLACE_WITH_ADMIN_EMAIL`, `REPLACE_WITH_ADMIN_NAME` |
| `ORDURA_CASHIER_EMAIL`, `ORDURA_CASHIER_NAME` | `REPLACE_WITH_CASHIER_EMAIL`, `REPLACE_WITH_CASHIER_NAME` |
| `ORDURA_WASSALI_STORE_ID`, `ORDURA_LUQMA_STORE_ID` | `REPLACE_WITH_WASSALI_STORE_ID`, `REPLACE_WITH_LUQMA_STORE_ID` |

السكربت يطلب كلمتي المرور دون إظهارهما ويحافظ على كلمات مرور الحسابات الموجودة. يطبع معرفَي الربط ومعرف المطعم بعد نجاح المعاملة، لا الأسرار. يستخدم أسماء «وصّلي» و«لقمة» مع رموز المصدر المسجلة في المحولات `mock_partner_a` و`mock_partner_b`.

## 2. متغيرات Render

بعد تجهيز القاعدة، استخدم [Blueprint](../../render.yaml) لإنشاء خدمة واحدة في Frankfurt. `/health` يفحص اتصال قاعدة البيانات ويعيد 503 عند تعذره. يمكن ضبط مراقبة GET كل 10 دقائق على عنوان الخدمة مع `/health`. خدمة Render المجانية تتوقف بعد 15 دقيقة بلا طلبات ولها 750 ساعة مشتركة شهريًا. ويمكن إيقاف مشروع Supabase المجاني بعد الخمول. هذا إعداد عرض منخفض التكلفة دون ضمان توفر 24/7. [Render Free](https://render.com/docs/free)، [Supabase Free](https://supabase.com/pricing)

| المتغير | القيمة |
| --- | --- |
| `PYTHON_VERSION` | `3.13.12` |
| `ENVIRONMENT` | `production` |
| `DEBUG` | `false` |
| `EMBED_WORKERS_IN_API` | `true` |
| `ALLOW_DEV_MOCK_PARTNER_AUTH` | `false` |
| `AUTH_REFRESH_COOKIE_SECURE` | `true` |
| `AUTH_REFRESH_COOKIE_SAMESITE` | `lax` مع Vercel rewrite |
| `CORS_ORIGINS` | `["https://ordura.vercel.app","https://ordura-wassali.vercel.app","https://ordura-luqma.vercel.app"]` |
| `APP_DATABASE_URL` | `postgresql+asyncpg://ordura_app.wkelgjokinaypkwumbyh:REPLACE_WITH_APP_PASSWORD_URL_ENCODED@aws-0-eu-central-1.pooler.supabase.com:5432/postgres?ssl=require` |
| `WORKER_QUEUE_DATABASE_URL` | `postgresql+asyncpg://ordura_worker_queue.wkelgjokinaypkwumbyh:REPLACE_WITH_QUEUE_PASSWORD_URL_ENCODED@aws-0-eu-central-1.pooler.supabase.com:5432/postgres?ssl=require` |
| `WORKER_PARSE_DATABASE_URL` | `postgresql+asyncpg://ordura_worker_parse.wkelgjokinaypkwumbyh:REPLACE_WITH_PARSE_PASSWORD_URL_ENCODED@aws-0-eu-central-1.pooler.supabase.com:5432/postgres?ssl=require` |
| `WORKER_APPLY_DATABASE_URL` | `postgresql+asyncpg://ordura_worker_apply.wkelgjokinaypkwumbyh:REPLACE_WITH_APPLY_PASSWORD_URL_ENCODED@aws-0-eu-central-1.pooler.supabase.com:5432/postgres?ssl=require` |
| `SECRET_KEY` | `REPLACE_WITH_SECRET_KEY` |
| `JWT_SECRET_KEY` | `REPLACE_WITH_JWT_SECRET_KEY` |
| `PARTNER_KEY_PEPPER_V1` | `REPLACE_WITH_PARTNER_KEY_PEPPER_V1` |
| `INTAKE_PRODUCTION_KEYS_JSON` | سجل مفاتيح Webhooks بحسب مثال OD-07 أدناه |

```powershell
python -c "import secrets; [print(k + '=' + secrets.token_urlsafe(48)) for k in ('SECRET_KEY', 'JWT_SECRET_KEY', 'PARTNER_KEY_PEPPER_V1')]"
```

الصق القيم الناتجة في Render فقط. يحتفظ كل process بأربع وصلات API كحد أقصى، ووصلتين لكل pool من خمسة pools للعمال بما فيها heartbeat وoutbound. المجموع الأقصى 14 وصلة عميل في العملية. افحص اتصالات Supavisor الفعلية وقت إعادة النشر وتأكد أن `session_user` و`current_user` يطابقان الدور الحقيقي لكل وصلة، وراقب استهلاك ذاكرة Render قبل التحويل.

## 3. تحويل ORDURA على Vercel

أضف هذا الـ rewrite إلى `frontend/vercel.json` بعد معرفة مضيف Render الفعلي. قيمة `REPLACE_WITH_RENDER_API_HOST` هي اسم المضيف فقط.

```json
{
  "rewrites": [
    {
      "source": "/api/:path*",
      "destination": "https://REPLACE_WITH_RENDER_API_HOST/api/:path*"
    }
  ]
}
```

اجعل `VITE_DATA_MODE=live`، وأزل `VITE_API_BASE_URL` ليستخدم المتصفح منشأ Vercel نفسه، وأزل `VITE_ALLOW_DEMO_BUILD`. اختبر login وrefresh وlogout عبر رابط Preview بإضافة منشأ المعاينة المحدد إلى إعدادات CORS للبيئة التي تختبر عليها. الإعداد الحالي يقرأ CSRF cookie من نطاق الواجهة، لذلك `SameSite=None; Secure` وحده لا يحل الاتصال المباشر بين نطاقي Vercel وRender. [Vercel external rewrites](https://vercel.com/docs/rewrites)

## 4. عقد الربط مع Ordura-Partners

### الوارد عبر OD-07

- وصّلي يرسل `POST /api/v1/ingest/mock_partner_a`، ولقمة يرسل `POST /api/v1/ingest/mock_partner_b`. الأنواع هي `ORDER_UPSERT` و`STATUS_CHANGE` وفق المحولين الحاليين.
- استخدم `Content-Type: application/json` و`X-Ordura-Key-Id` و`X-Ordura-Timestamp` و`X-Ordura-Delivery-Id` و`X-Ordura-Signature`. التوقيت ثواني Unix عشرية بلا أصفار بادئة، ضمن `INTAKE_TIMESTAMP_SKEW_WINDOW_SECONDS` (300 افتراضيًا). احتفظ بمعرف التسليم والحمولة نفسها عند إعادة المحاولة، واحسب توقيتًا وتوقيعًا جديدين.
- وقّع الأجزاء التالية بالترتيب: `ORDURA-WEBHOOK-v1`، معرف المفتاح، `POST`، مسار الطلب الخام بما فيه query إن وجدت، التوقيت كما أرسلته، معرف التسليم، والحمولة الخام قبل أي إعادة ترميز. غلّف كل جزء بصيغة `<byte_length>:<bytes>\n`، واجمعها. التوقيع `lowercase_hex(HMAC_SHA256(hex_decode(secret), framed_parts))`.
- لقراءة الإيصال، وقّع `GET /api/v1/ingest/events/{raw_event_id}` بالطريقة نفسها مع `GET` وحمولة فارغة. تقرأ الخدمة الإيصال فقط ضمن المطعم والتكامل المرتبطين بالمفتاح.
- ولّد مفتاحين مستقلين عبر `python -c "import secrets; print(secrets.token_hex(32)); print(secrets.token_hex(32))"`. ضع لكل مفتاح سجله في `INTAKE_PRODUCTION_KEYS_JSON` على Render. `PARTNER_KEY_PEPPER_V1` مستقل، وجدول `partner_api_credentials` يظل معزولًا.
- إعداد Render بعد التهيئة:

```json
{
  "wassali-v1": {
    "source_code": "mock_partner_a",
    "tenant_id": "REPLACE_WITH_TENANT_UUID",
    "integration_id": "REPLACE_WITH_WASSALI_INTEGRATION_UUID",
    "secret": "REPLACE_WITH_WASSALI_64_HEX_SECRET"
  },
  "luqma-v1": {
    "source_code": "mock_partner_b",
    "tenant_id": "REPLACE_WITH_TENANT_UUID",
    "integration_id": "REPLACE_WITH_LUQMA_INTEGRATION_UUID",
    "secret": "REPLACE_WITH_LUQMA_64_HEX_SECRET"
  }
}
```

### الصادر إلى الشركاء

| المسار | الرؤوس |
| --- | --- |
| `POST /api/sim/{brand}/sync/{catalog\|promotions\|order-status}` | `Content-Type: application/json`، `X-Idempotency-Key`، `X-Correlation-Id`، `X-Partner-Sync-Token` |
| `GET /api/sim/{brand}/sync/reconcile?tenant_id={tenant_id}` للشريك الذي يدعم المطابقة | `X-Partner-Sync-Token` |

استخدم `partner_a` لوصّلي و`partner_b` للقمة في مسارات BFF. بعد نشر BFF في نطاق HTTPS وتحديثه لتوقيع طلباته الواردة إلى ORDURA، اضبط `OUTBOUND_SYNC_ENDPOINTS_JSON` بحسب `source_code` الحقيقي. مثال القيمة `{"mock_partner_a":{"base_url":"https://REPLACE_WITH_WASSALI_HOST","sync_token":"REPLACE_WITH_WASSALI_OUTBOUND_TOKEN"},"mock_partner_b":{"base_url":"https://REPLACE_WITH_LUQMA_HOST","sync_token":"REPLACE_WITH_LUQMA_OUTBOUND_TOKEN"}}`. افحص قبول الطلب، رجوع الحالة، المزامنة وعزل المطاعم قبل تحويل Vercel.
