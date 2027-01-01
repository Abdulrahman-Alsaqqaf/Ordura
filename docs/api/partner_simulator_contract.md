# مسودة عقود محاكيات الشركاء S2-1

مرجع المتطلبات v1.1.1، الأقسام 7 و12 و14. الشريك A هو وصّلي (`mock_partner_a`) والشريك B هو لقمة (`mock_partner_b`). هذه عقود التبادل كما يعمل بها التطبيقان الآن، محلياً وفي الإنتاج.

## من الشريك إلى ORDURA

يرسل كل شريك `POST /api/v1/ingest/{source_code}` بنوع `application/json` وبتوقيع. محلياً يُستخدم `ORDURA-DEV-AUTH-v1`، وفي الإنتاج `ORDURA-WEBHOOK-v1` (`OD-07`) الموصوف في [دليل النشر](../development/render_supabase_deployment.md). تفاصيل الطلب الموقّع وحدود الحجم والاستعلام عن الإيصال في القسم 4 من [عقد ORDURA الحالي](phase2_backend_api_contract.md). يربط ORDURA المرسل بالمستأجر والتكامل من بيانات اعتماد الخادم. يُرسل `Idempotency-Key` بقيمة معرّف التسليم و`X-Correlation-ID` بقيمة تتبع ثابتة طوال المحاولات. بوابة ORDURA الحالية تعتمد `X-Ordura-Delivery-Id` الموقّع والبايتات الأصلية لمنع التكرار. عند إعادة المحاولة يُعاد استخدام نفس الجسم والمعرّفات مع توقيع حديث.

| الحقل | وصّلي | لقمة |
| --- | --- | --- |
| نوع الحدث | `envelope.event_type`: `ORDER_CREATED` أو `ORDER_UPDATED`، أو `ORDER_STATUS_CHANGED` أو `ORDER_CANCELLED` | `notice_kind`: `TICKET_CREATE` أو `TICKET_UPDATE`، أو `TICKET_STATE` أو `TICKET_VOID` |
| هوية الحدث | `envelope.event_id` نص | `notice_id` نص اختياري. يشتق المحوّل مفتاحاً عند غيابه |
| هوية المتجر والطلب | `merchant.store_id` و`order.order_ref` نصان | `vendor_outlet_code` و`ticket_no` نصان |
| الحالة كما يرسلها الشريك | `order.status` مثل `STORE_ACCEPTED` | `state_code` مثل `20_CONFIRMED` |
| الزمن | `envelope.occurred_at` و`order.placed_at` للطلب، بصيغة ISO 8601 مع المنطقة الزمنية | `created_local_time` و`last_modified_local_time` للطلب، و`event_local_time` لتغيير الحالة، بوقت محلي في `Asia/Aden` |
| مبلغ الطلب وعملته | `order.currency` نص ISO 4217 و`order.totals` وفيه `total` و`subtotal` و`discount` و`delivery_fee` و`tax` | `currency_code` نص ISO 4217 و`grand_total` و`items_subtotal` و`promo_discount` و`shipping_fee` و`vat_amount` |
| البنود | `order.lines[]`: `line_no` و`quantity` عددان صحيحان، `item_name` نص، `unit_price` و`line_total` مبلغ، و`external_item_id` و`item_description` و`modifiers[]` اختيارية | `basket[]`: `pos` و`qty` عددان صحيحان، `title` نص، `unit_cost` و`line_total` مبلغ، و`sku` و`desc` و`addons[]` اختيارية |
| خيارات البنود | `name` نص و`price_delta` مبلغ و`quantity` عدد صحيح | `label` نص و`extra_cost` مبلغ و`count` عدد صحيح |
| الإلغاء | `order.cancelled_at` و`order.cancel_reason` | `voided_local_time` و`void_reason` |

المبالغ أعلاه نصوص عشرية بـ 3 منازل في حمولات المحاكي. تحديث الحالة يرسل الهوية والحالة وزمن الحدث؛ تفاصيل البنود والمبالغ تخص إنشاء الطلب أو تحديث محتواه. يرسل وصّلي أيضاً `order.revision_seq` عدداً صحيحاً موجباً.

### مهلة الإلغاء قبل الإرسال

يبقى الطلب المؤكد 15 ثانية في تطبيق التوصيل، ويمكن للعميل إلغاؤه خلالها فقط. الطلب الملغى في المهلة لا يُرسل إلى ORDURA. بعد المهلة يُرسل الطلب ويرفض الخادم إلغاء العميل. المدة ثابت واحد في `shared/cancel_window.ts` بمستودع الشركاء.

### تطبيع نتيجة الاستيعاب

يحوّل عميل الشريك رد البوابة إلى نتيجة العقد المشتركة الموضحة أدناه. `202` و`raw_event_id` يعنيان `ACCEPTED` في طابور المعالجة؛ تُقرأ نتيجة المعالجة النهائية من مسار الإيصال الموقّع. إعادة التسليم المطابق تعيد نفس الإيصال. رموز `400/401/413/415` نهائية للمحاولة الحالية وتُشتق الشيفرة من `reason_code`. تُصنّف `429/503` وانتهاء المهلة كأخطاء مؤقتة. يستخدم العميل معرّف التتبع الذي أرسله إذا لم ترجعه البوابة.

## من ORDURA إلى الشريك

جميع المسارات تبدأ بـ `POST /api/sim/{brand}/sync/`، و`brand` إما `partner_a` أو `partner_b`. مصادقة المحاكي بترويسة `X-Partner-Sync-Token` من إعدادات الخادم.

| المسار | حقول الجسم |
| --- | --- |
| `order-status` | `external_store_id` و`externalOrderId` و`orduraOrderId` نصوص، `operationalStatus` إحدى قيم `PENDING_RESTAURANT` و`ACCEPTED` و`PREPARING` و`READY_FOR_PICKUP` و`HANDED_TO_COURIER` و`REJECTED` و`CANCELLED_EXCEPTION`، `version` عدد صحيح موجب و`occurredAtIso` وقت ISO 8601 و`reason` نص اختياري أو null. التسليم للمندوب يسبق تسليم العميل |
| `catalog` | `external_store_id` نص، `syncVersion` عدد صحيح موجب، `items` مصفوفة أصناف. تغييرات السعر والتوفر تستخدم نفس المسار بإرسال الصنف بعد التغيير |
| `promotions` | `external_store_id` نص، `syncVersion` عدد صحيح موجب، `action` بقيمة `UPSERT` أو `EXPIRE`، و`promotion` كائن العرض |

الصنف يحتوي `canonicalMenuItemId` و`internalSku` و`nameAr` و`categoryAr` كنصوص، `externalItemId` و`descriptionAr` كنص أو null، `imageUrl` و`isPopular` اختياريان، `basePriceMinor` و`channelPriceMinor` كمبالغ صحيحة (1000 = 1 YER ويدعم سعر القناة null)، `isPublished` و`isAvailable` منطقيان، `branchIds` مصفوفة نصوص، `modifiers` مصفوفة خيارات و`syncVersion` عدد صحيح. الخيار يحتوي `id` و`nameAr` كنصين و`priceDeltaMinor` مبلغ صحيح و`group` اختياري (`size` أو `extra`).

العرض يحتوي `promotionId` و`nameAr` و`badgeAr` كنصوص، `discountType` بقيمة `PERCENTAGE` أو `FIXED_AMOUNT` أو `FIXED_PRICE`، `discountValue` كنسبة صحيحة من 1 إلى 90 أو مبلغ صحيح، `targetItemIds` و`targetBranchIds` مصفوفتَي نصوص، `startsAtIso` و`endsAtIso` وقتَي ISO 8601، `isActive` منطقي و`syncVersion` عدد صحيح.

يتحقق المستقبل من المتجر النشط ضمن بيانات الشريك، ويشتق منه نطاق المطعم. إذا أُرسل `tenantId` فيجب أن يطابق الربط. في تحديث الحالة يجب أن يطابق الطلب المتجر أيضاً. تستخدم المحاكيات أسعار المطعم وتجاوز سعر القناة. توزيع التحديث على المتاجر قرار توجيه.

### قواعد الاستقبال عند التطبيق

- **مطابقة الصنف:** برقم الصنف في التطبيق (`externalItemId`). إذا لم يكن للطرفين رقم، فبالاسم المطابق تماماً. لا تُنشأ نسخة ثانية من صنف مرتبط.
- **حالة الطلب:** لا تعود إلى الخلف. التحديث الأقدم يُرد عليه بـ `STALE_VERSION_IGNORED`.
- **إبلاغ المنصة:** بعد تطبيق حالة المطعم يرسل التطبيق الحالة الجديدة إلى ORDURA عبر مسار الاستيعاب.
- **طلب غير معروف:** `404`.
- **تكرار تحديث مرفوض:** يبقى مرفوضاً بالنتيجة نفسها.

### التتبع والنتيجة

للعميل الجديد ترويستا `Idempotency-Key` و`X-Correlation-ID` إلزاميتان. معرّف العملية فريد لكل شريك ويُعاد استخدامه لنفس الجسم عند إعادة المحاولة. مستقبل المحاكي يدعم أيضاً مسار التوافق الذي تستخدمه ORDURA حالياً، وفيه `X-Idempotency-Key` و`idempotencyKey` في الجسم، ويمكن أن يرسل `tenantId` ضمن الحمولة القديمة.

| النتيجة | العقد |
| --- | --- |
| تأكيد | `200 { "outcome": "APPLIED", "correlation_id": "…" }`، ويجوز `DUPLICATE_IGNORED` أو `STALE_VERSION_IGNORED` مع الحفاظ على الأثر السابق |
| خطأ مؤقت | `503 { "error": "TEMPORARILY_UNAVAILABLE", "retryable": true, "correlation_id": "…" }`، وقد يُرسل `Retry-After`. انتهاء المهلة قد لا ينتج رد HTTP، لذلك تعاد المحاولة بنفس المفتاح |
| خطأ نهائي | `400` للحقل المفقود أو غير المتوافق، `401` للمصادقة، `404` لمتجر أو طلب خارج النطاق. الجسم `{ "error": "<code>", "retryable": false, "correlation_id": "…" }` |
| قدرة غير مدعومة | `422` مع `error: "CAPABILITY_UNSUPPORTED"` و`retryable: false`. تعرض المنصة الحاجة لمسار بديل، وفق المصفوفة |

تحاول ORDURA الإرسال حتى 20 مرة خلال نصف ساعة تقريباً، ثم يحتاج التحديث إعادة يدوية من صفحة المزامنة. تُحفظ نتيجة كل شريك مستقلة. نجاح وصّلي يبقى سارياً عندما يرد لقمة بعطل، وتستهدف المحاولة التالية الشريك الذي أعاد خطأ مؤقتاً.

## مصفوفة القدرات

| القدرة | وصّلي | لقمة |
| --- | --- | --- |
| إنشاء الطلب وتحديثه وتغيير حالته | عقد Order | عقد Ticket |
| قبول ورفض وتجهيز وجاهزية وتسليم للمندوب | مدعوم في مخزن الشريك الدائم | مدعوم في مخزن الشريك الدائم |
| السعر والتوفر | تحديث الصنف، حتى 100 صنفاً | إرسال القائمة، حتى 50 صنفاً في الطلب |
| العروض | واجهة عروض أصلية وجدولة | واجهة عروض أصلية وجدولة |
| التسوية بالقراءة | مدعومة | مدعومة |
| معدل الإرسال المعلن (لا تطبّقه ORDURA آلياً) | 120 في الدقيقة | 60 في الدقيقة |

يطبّق لقمة قائمة الأصناف المرسلة بحسب معرّفاتها وإصداراتها. لإيقاف صنف، ترسل القائمة `isAvailable: false` صراحةً.

## مرجع مخططات OpenAPI وJSON Schema

النسخة المعتمدة في `docs/api/partner_contracts/` داخل ORDURA. يستخدم الملفان OpenAPI 3.1 مع JSON Schema في `components.schemas`. [الوارد إلى ORDURA](partner_contracts/inbound.openapi.json)، [الصادر إلى الشركاء](partner_contracts/outbound.openapi.json).

يحتفظ مستودع الشركاء بنسخة من ملفات العقد تحت `contracts/ordura/` مرتبطة بإصدار وبصمة المصدر. يُراجع التغيير أولاً في مصدر العقد، ثم تُنسخ الملفات نفسها إلى مستودع الشركاء وتُقارن البصمات قبل الاعتماد. تُجرى المقارنة محلياً بالأمر `python scripts/check_partner_contract_parity.py` والمستودعان متجاوران.
