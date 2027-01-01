# دليل التشغيل الإنتاجي والاستجابة للحوادث والنسخ الاحتياطي (ORDURA Production Operations Runbook)

> المرجع التشغيلي العملي لمنصة **ORDURA** وتكاملها مع **وصّلي (`mock_partner_a`)** و**لقمة (`mock_partner_b`)** في الإنتاج.
> **آخر تدقيق إنتاجي (`ordura-prod`):** `2027-01-01` — المراجعة **`a3b45f661717` (`Migration 017 — head`)**، إجمالي **`51` جدولًا في `public`** (`50` جدولًا تطبيقيًا + `alembic_version`)، و`0 ERROR / 0 WARN` في Supabase Security Advisors.
> لا تضع كلمات مرور أو روابط DSN أو مفاتيح توقيع داخل هذا الملف أو داخل Git.

---

## 1. فحص الصحة السريع (Production Health Checklist)

تحقق من المسارات التالية (دون إرسال بيانات اعتماد):

| الخدمة | الرابط | النتيجة المتوقعة |
|---|---|---|
| **ORDURA API** | `https://ordura-api.onrender.com/health` | `200` + ترويسات الأمان الكاملة (`nosniff`, `DENY`, `strict-origin-when-cross-origin`, `Permissions-Policy`, `HSTS`) |
| **إغلاق التوثيق التفاعلي** | `https://ordura-api.onrender.com/docs` و`/openapi.json` | `404` في الإنتاج |
| **منع تخزين الجلسات** | `https://ordura-api.onrender.com/api/v1/auth/me` | `401` + `Cache-Control: no-store` |
| **لوحة ORDURA** | `https://ordura.vercel.app/` و`/api/v1/health` | `200` + ترويسات الأمان |
| **وصّلي ولقمة** | `https://ordura-wassali.vercel.app/` و`https://ordura-luqma.vercel.app/` | `200` + ترويسات الأمان |
| **Partner BFF** | `https://ordura-partners-bff.onrender.com/api/sim/health` | `200 healthy` (`partner_a: postgresql_up`, `partner_b: postgresql_up`) |

---

## 2. التعامل مع تنبيهات المزامنة وقاطع الدائرة (`OutboundSyncHealthBanner`)

عندما يظهر شريط التنبيه الأحمر/الأصفر في `/dashboard` أو `/cashier`:
1. اضغط **فتح مراقب المزامنة** (`/catalog/sync`) لمعرفة القناة المتأثرة (`mock_partner_a` / `mock_partner_b`).
2. افحص سبب الفشل:
   - `HTTP_503_SERVER_ERROR` / `Timeout` / سكون `Render Free`: انتظر استيقاظ `ordura-partners-bff` أو تحقق من `/api/sim/health`، ثم اضغط **إعادة المحاولة** للحدث (`FAILED`).
   - `HTTP_401` / `HTTP_403`: تحقّق من تطابق `OUTBOUND_SYNC_ENDPOINTS_JSON` في `ordura-api` مع `PARTNER_{A|B}_SYNC_TOKEN` في `ordura-partners-bff`.
   - `UNMAPPED`: اربط الصنف أولاً في `/catalog/mappings`.
3. بعد استقرار القناة، نفّذ **مطابقة الآن (`Reconcile`)** للتأكد من تطابق الإصدارات والأسعار والتوفر دون تكرار أحداث.

---

## 3. مراقبة أول إقفال آلي لاتفاقات التسوية (`settlement_automation`)

- تُراجع الاتفاقات عبر `GET /api/v1/settlements/agreements` (أو تبويب `/settlements`).
- عند نهاية نافذة `period_end` (`2026-12-31 21:00 UTC` / `2027-01-01 00:00` بتوقيت اليمن للدفعة الأولى):
  1. تأكد من استيقاظ `ordura-api` وعدم توقف العامل المدمج (`EMBED_WORKERS_IN_API=true`).
  2. تحقق أن لكل فرع وشركة وعملة مسودة واحدة فقط (`DRAFT`) دون تكرار مطالبات (`uq_settlement_orders_active_order`).
  3. راجع إجمالي المطعم (بعد استبعاد رسوم التوصيل) ونسبة العمولة المسجلة، ثم اعتمد المسودة وسجّل الدفعة الجزئية أو الكاملة يدوياً.

---

## 4. النسخ الاحتياطي والاستعادة (`Backup & Restore Drill`)

> **قاعدة أمان:** اختبر الاستعادة دائماً في مشروع أو قاعدة اختبار مؤقتة، ولا تكتب فوق قاعدة الإنتاج الحية.

### أ. Supabase (`ordura-prod`)
- فعّل/راجع النسخ الاحتياطي اليومي في لوحة Supabase (`Database → Backups`).
- لأخذ نسخة منطقية للقراءة فقط عبر `pg_dump` (في جلسة آمنة):
  ```powershell
  pg_dump --format=custom --no-owner --no-privileges --dbname="$env:SUPABASE_BACKUP_DSN" --file="ordura_prod_backup.dump"
  ```
- للتحقق من سلامة النسخة: استعدها في قاعدة اختبار فارغة بـ `pg_restore` وتأكد من:
  - تطابق `alembic_version` (**`a3b45f661717`** — `Migration 017`) وعدد الجداول التطبيقية (**`50`**، بإجمالي `51` مع `alembic_version`).
  - بقاء `ENABLE + FORCE RLS` مفعّلاً على جميع الجداول التطبيقية الـ **`50`**، وبقاء مشغّلَي `append-only` (`trg_dae_append_only`, `trg_pbs_append_only`) بدوال مضبوطة بـ `SET search_path = pg_catalog, public`.
  - تطابق عدد المطاعم والطلبات والتسويات (`tenants`, `orders`, `settlements`).

### ب. Neon (`ordura-wassali-data` و`ordura-luqma-data`)
- احتفظ بلقطة فرع/Branch مستقلة (`Restore / Branching`) في Neon قبل أي ترحيل أو تغيير كبير.
- تحقق من عدم مشاركة نفس الرابط بين المشروعين، وتطابق `external_store_id` وعدد المطاعم والأصناف.

---

## 5. تدوير كلمة مرور `ordura_migrator` والترحيلات المستقبلية

- دور `ordura_migrator` لا يُستخدم في `ordura-api` الحي، لذا تدويره آمن ولا يسبب أي انقطاع:
  1. في **Supabase SQL Editor** شغّل: `ALTER ROLE ordura_migrator WITH PASSWORD '<STRONG_NEW_PASSWORD>';` واحفظها في مدير الأسرار ثم احذف الاستعلام من سجل المحرر.
  2. عند تطبيق أي Alembic Migration مستقبلية:
     ```powershell
     $env:ENVIRONMENT = 'development'
     $sec = Read-Host 'Password' -AsSecureString
     $plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
     $encoded = [uri]::EscapeDataString($plain)
     $env:ALEMBIC_DATABASE_URL = "postgresql+asyncpg://ordura_migrator.wkelgjokinaypkwumbyh:${encoded}@aws-0-eu-central-1.pooler.supabase.com:5432/postgres?ssl=require"
     $plain = $null; $encoded = $null; $sec = $null
     .venv\Scripts\python.exe -m alembic -n supabase current
     .venv\Scripts\python.exe -m alembic -n supabase upgrade <APPROVED_REVISION>
     Remove-Item Env:ALEMBIC_DATABASE_URL, Env:ENVIRONMENT -ErrorAction SilentlyContinue
     ```

---

## 6. ضم مطعم / فرع / شريك جديد

1. سجّل المطعم والفرع والتكاملات داخل `ORDURA` (أو عبر `scripts/seed_supabase_onboarding.py` بدور `ordura_app`).
2. سجّل مفاتيح `OD-07` الفريدة ومفاتيح المزامنة في بيئتي `ordura-api` و`ordura-partners-bff` (مفاتيح مستقلة لكل زوج مطعم/شركة).
3. انشر المطعم في الشركتين عبر `node scripts/publish_restaurant.ts <manifest.json>` في `Ordura-Partners`.
4. تحقق من تطابق العقود (`python scripts/check_partner_contract_parity.py`) واجتياز `tests/test_partner_adapter_contract.py` عند إضافة شريك ثالث (`Adapter` جديد فقط دون لمس دورة الكاشير).

---

## 7. قائمة التهيئة السريعة قبل العرض/المناقشة (`Render Free Cold-Start Warm-up`)

1. قبل بدء العرض أو المناقشة بحوالي **`5` دقائق**، أرسل طلب قراءة بسيطًا لإيقاظ خادمي `Render Free`:
   - `https://ordura-api.onrender.com/api/v1/health` (انتظر حتى يعيد `200 OK` و`database.connected: true`).
   - `https://ordura-partners-bff.onrender.com/api/sim/health` (انتظر حتى يعيد `200 healthy` مع `partner_a/b: postgresql_up`).
2. افتح `https://ordura.vercel.app/` وتأكد من سرعة الاستجابة، واحتفظ برابط **`https://ordura.vercel.app/demo`** كخيار عرض فوري معزول عن بيانات الإنتاج في حال تباطؤ الشبكة أو إعادة إيقاظ `Render Free`.

---

## 8. الإقفال الآلي للتسويات

**نتيجة أول إقفال:** أُنشئت خمس مسودات لشهر ديسمبر في `2027-01-01` الساعة 16:27 بتوقيت اليمن، بلا طلب محسوب مرتين. تأخر الإقفال نحو 16 ساعة ونصف لأن الخادم المجاني كان نائماً، فلا سجلات له طوال المدة. لا يضيع شيء عند التأخر، فالعامل يقفل الفترة المنتهية فور استيقاظه.

**عند نهاية كل فترة:**

1. بعد منتصف الليل بتوقيت اليمن بحوالي **دقيقتين**، أيقظ الخادم بزيارة `https://ordura-api.onrender.com/health` (قراءة فقط).
2. افتح شاشة **`/settlements`** وتحقق من إنشاء مسودات (`DRAFT`) تسويات الفترة تلقائيًا لكل فرع وشركة وعملة دون تكرار مطالبات (`uq_settlement_orders_active_order`).
3. راجع صافي مبيعات المطعم (باستبعاد `delivery_fee`) ونسبة العمولة المطبقة قبل الاعتماد اليدوي.
