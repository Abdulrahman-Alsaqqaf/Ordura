# مهام القبول والنشر وتطوير التشغيل

- [x] القبول المحلي. نجح `scripts/verify_local_acceptance.py` عبر عناوين العرض وقواعده المعزولة، وشمل الرفض والإلغاء ومنع التكرار والتسوية الجزئية وتحديث الكتالوج. دليل الجولة `acceptance-2b6547d6b4b2.json`.
- [x] حماية طلبات العملاء في Partner BFF. نجح اختبار عزل الحسابات والشركاء، وإلغاء المالك للطلب قبل التجهيز، ورفض تغيير الحالة دون تصريح، ومزامنة تسليم الكاشير على الشريكين.
- [x] تأمين جلسات المتصفح. تحقق Chrome من كوكيز `HttpOnly` و`Secure` و`SameSite=Strict` في وصّلي ولقمة، ونجحت إعادة اختبار الدخول والخروج والطلبات والمزامنة. دليل القبول المحلي `acceptance-16cc8ae84e92.json`. يتطلب النشر وسيطاً من نفس الأصل عبر HTTPS.
- [x] تشديد الإنتاج في الـ Backend والواجهات: تعطيل `/docs` و`/redoc` و`/openapi.json` في الإنتاج مع `SecurityHeadersMiddleware`، وإضافة ترويسات الأمان في `vercel.json` للمشاريع الثلاثة (`ordura.vercel.app`, `ordura-wassali.vercel.app`, `ordura-luqma.vercel.app`).
- [x] ربط صور مطاعم صنعاء السبعة والأصناف الـ 43 محلياً في `Ordura-Partners` (`shared/media_resolver.ts`) مع أولوية كاملة للصور القادمة من `ORDURA`.
- [x] تسريع إجراءات الكاشير (إيقاف الصنف النافد سريعاً مع حالة المزامنة لكل شريك وإعادة المزامنة من داخل `/cashier` عبر `CashierAvailabilityDrawer` المرتبط بصلاحية `catalog.manage_inventory`).
- [x] الطباعة عند الطلب والتصدير بصيغة PDF من المتصفح لتفاصيل الطلب (`/orders/:orderId`) وتقارير التحليلات والتنبؤ (`/analytics`, `/forecasting`) عبر `frontend/src/lib/print_document.ts` (إضافةً لتذاكر الكاشير وكشف التسويات القائمة).
- [x] فاحص تطابق بصمات عقود الشركاء OpenAPI 3.1 (`scripts/check_partner_contract_parity.py`) بين `docs/api/partner_contracts/` و`contracts/ordura/`.
- [x] إعداد الترحيل القابل للتراجع `Migration 015` (`e1f23d441515`) لتثبيت `search_path` في دوال `append-only` الأربع (`trg_fn_{ooe,sp,sae,cae}_append_only`).
- [ ] تطبيق `Migration 015` على `ordura-prod` (Supabase) عبر `python -m alembic -n supabase upgrade e1f23d441515` بدور `ordura_migrator` ثم التحقق من اختفاء تحذيرات `0011_function_search_path_mutable`.
- [ ] مراقبة أول إغلاق تلقائي فعلي لـ `settlement_automation` بعد `2026-12-31 21:00 UTC` (`2027-01-01 00:00` بتوقيت اليمن) وقياس تأخر العامل والتعافي.
- [ ] التحقق البصري الفعلي على الجوال (RTL) للواجهات المنشورة حياً في وصّلي ولقمة وORDURA، وإضافة اختبارات العقد الآلية لضم شريك ثالث دون تعديل دورة الكاشير.
- [ ] تصميم وتنفيذ القيد العكسي/التصحيحي للدفعات المسجلة (`settlement_payments` reversal) وصلاحية الطباعة/التصدير الديناميكية بعد اختبار حي على PostgreSQL المعزول (`15432`).
- [ ] اختيار استضافة مستمرة لإزالة قيود سكون Render Free، وإعادة اختبار التحمل (`10,000+` طلب/يوم) على دورة `Handed to Courier` وHTTPS، وتوثيق دورة النسخ الاحتياطي والاستعادة.
