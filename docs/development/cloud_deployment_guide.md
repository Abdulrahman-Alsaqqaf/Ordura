# نشر ORDURA ووصّلي ولقمة

## المعاينة السحابية التجريبية

أنشئ ثلاثة مشاريع في Cloudflare Pages. اربط مشروع لوحة المنصة بمستودع ORDURA، واربط مشروعَي وصّلي ولقمة بمستودع `Ordura-Partners`. اختر فرع مراجعة لكل مستودع وفعّل معاينات طلبات الدمج. [إعداد بناء Cloudflare Pages](https://developers.cloudflare.com/pages/configuration/build-configuration/)

| المشروع | مجلد الجذر | أمر البناء | مجلد النشر بالنسبة إلى الجذر | متغيرات المعاينة |
| --- | --- | --- | --- | --- |
| ORDURA | `frontend` | `npm run build` | `dist` | `VITE_DATA_MODE=mock` و`VITE_ALLOW_DEMO_BUILD=true` |
| وصّلي | جذر المستودع | `npm run build:partner-a` | `dist/partner_a` | `VITE_PARTNER_DATA_MODE=local` |
| لقمة | جذر المستودع | `npm run build:partner-b` | `dist/partner_b` | `VITE_PARTNER_DATA_MODE=local` |

اختر Node.js 24 لكل مشروع. هذه المعاينات تعمل ببيانات تجريبية لكل واجهة على حدة. استخدمها لمراجعة التنقل، وتثبيت PWA، وعرض الطلب والسلة على الجوال.

## بيئة التكامل المستضافة

1. **PostgreSQL.** جهّز قواعد مستقلة للمنصة ولكل شريك. لدى ORDURA عناوين اتصال منفصلة للأدوار `APP_DATABASE_URL` و`ALEMBIC_DATABASE_URL` و`WORKER_QUEUE_DATABASE_URL` و`WORKER_PARSE_DATABASE_URL` و`WORKER_APPLY_DATABASE_URL`. جهّز الأدوار والصلاحيات أولاً، ثم طبّق ترحيلات الإصدار المعتمد على قاعدة النشر عبر `ordura_migrator`. خصص `PARTNER_A_DATABASE_URL` و`PARTNER_B_DATABASE_URL` لخادم الشريكين. أسماء المتغيرات موثقة في `.env.example` بكل مستودع.
2. **API المنصة.** أنشئ Render Web Service من جذر مستودع ORDURA على Python 3.13. أمر البناء `pip install -r requirements.txt`. أمر التشغيل `uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT`. مسار الصحة `/health`. خزّن عناوين الاتصال والأسرار في إعدادات الخادم. [Render Web Services](https://render.com/docs/web-services) · [Render Health Checks](https://render.com/docs/health-checks)
3. **عامل المعالجة.** أنشئ Background Worker مستقلاً من الإصدار نفسه وبنفس اعتماديات الـAPI. شغّل `python -m backend.app.workers` مع أدوار العامل الخاصة. افحص انتقال الطلب من الاستيعاب إلى المعالجة، لأن فحص صحة الـAPI وحده لا يغطي الطابور. [Render Service Types](https://render.com/docs/service-types)
4. **خادم وصّلي ولقمة.** أنشئ Render Web Service واحداً من جذر `Ordura-Partners` باستخدام `Dockerfile.bff`. اضبط `PARTNER_BFF_HOST=0.0.0.0` و`PARTNER_BFF_PORT=8100`، ومسار الصحة `/api/sim/health`. للبيئة المتصلة جهّز `PARTNER_BFF_MODE=live` وعناوين قواعد الشريكين و`ORDURA_API_BASE_URL` ورموز التكامل في إعدادات الخادم. طبّق مخطط كل شريك في خطوة تهيئة معتمدة قبل توجيه حركة المستخدمين.
5. **ربط المتصفح.** ابنِ المنصة بـ`VITE_DATA_MODE=live` و`VITE_API_BASE_URL` فارغاً للطلبات النسبية. مرّر `/api/*` من نطاق المنصة إلى الـAPI باستخدام Pages Functions أو بوابة HTTPS مكافئة. ابنِ الشريكين بـ`VITE_PARTNER_DATA_MODE=bff` وأبقِ عنوان كل API نسبياً تحت `/api/sim`. مرّر `/api/sim/*` من نطاق كل تطبيق إلى BFF مع الحفاظ على المسار والاستعلام و`Set-Cookie`. اضبط قوائم الأصول المسموح بها على النطاقات الفعلية. تحقق أن مسارات الـAPI تصل إلى الخادم بينما تعمل روابط الواجهة المباشرة بعد إعادة التحميل. [Pages Functions](https://developers.cloudflare.com/pages/functions/) · [Cloudflare SPA serving](https://developers.cloudflare.com/pages/configuration/serving-pages/)

تشغيل استقبال Webhooks علناً يعتمد على اعتماد وتنفيذ المصادقة الإنتاجية `OD-07`. يتوقف توقيع التطوير في وضع `production`. حتى إغلاق البوابة، المعاينة العامة تستخدم بيانات تجريبية، ويُختبر التكامل محلياً في البيئة المعزولة المصرّح بها.

تصلح خدمات Render المجانية للمعاينات، وتدخل في السكون عند الخمول. قاعدة Render Postgres المجانية تنتهي بعد 30 يوماً، وBackground Worker يتطلب خطة مدفوعة على Render. ضع هذه الحدود في حسابك إذا كان المطلوب استمرار العمل والبيانات. [حدود Render المجاني](https://render.com/docs/free)

## ترتيب إتاحة النسخة على GitHub

1. حدّث مراجع GitHub، وراجع تقدم `main` في المستودعين وطلب دمج التنبؤ قبل تحضير فروع المراجعة.
2. اجمع فقط الشيفرة والاختبارات وعقود التكامل المرتبطة بكل مستودع. تحقق من استبعاد `.env` وبيانات الاختبار ومخرجات البناء ونسخ تطبيقات الشركاء.
3. شغّل اختبارات ORDURA المعتمدة، وبناء المنصة، واختبارات الشريكين، وبناء كل تطبيق. أكمل اختبار طلب حقيقي في بيئة الاختبار المعزولة قبل أي إطلاق متصل.
4. ارفع فروع المراجعة وافتح Pull Request لكل مستودع. اربط معاينة النشر بالفرع، وافحص الدخول والخروج، وعزل الطلبات، وتغييرات حالة الطلب، وتحديث الكتالوج، واستمرار الحالة بعد إعادة تشغيل الخوادم. ثبّت الإصدار المختبَر لكل خدمة قبل تحويل النطاقات إليه.
