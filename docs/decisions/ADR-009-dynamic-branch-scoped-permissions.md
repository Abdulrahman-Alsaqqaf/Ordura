# ADR-009: نموذج الصلاحيات الديناميكية المقيّد بالمستأجر والفرع فوق `Custom Auth`

## الحالة (Status)
**مقبول (Accepted) — مسار `S0` (فرع `feat/product-s0-s2-permissions-lifecycle`)**

## التاريخ (Date)
2026-12-26

## السياق (Context)
يعتمد النظام الحالي (`Migration 006`) على `Custom Auth` مع ثلاثة أدوار ثابتة فقط (`PLATFORM_SUPER_ADMIN`, `RESTAURANT_ADMIN`, `BRANCH_SUPERVISOR`). تحتاج إدارة المطاعم والكاشير إلى صلاحيات ديناميكية دقيقة يخصصها مالك المطعم لكل مستخدم على مستوى المستأجر (`Tenant`) أو الفرع (`Branch`)، مع التحقق الإلزامي داخل Backend واحترام عزل المستأجرين والفروع وسجل التدقيق الأمني.

## القرار (Decision)

### 1. البناء فوق `Custom Auth` دون استبداله
- تبقى جلسات `auth_sessions`، وتدوير `auth_refresh_tokens` (`ordura_definer_auth`)، و`Argon2id`، و`HttpOnly Refresh Cookie`، و`Double-Submit CSRF` كما هي دون تغيير.
- تُضاف جداول الصلاحيات الجديدة عبر `Migration 007` الخطية:
  - `permissions`: مرجع المنصة الثابت لمفاتيح الصلاحيات.
  - `user_permissions`: تعيينات ديناميكية مقيّدة بـ `tenant_id` (و`branch_id` اختيارياً حيث `NULL` يعني نطاق المستأجر كاملاً) مع عمود `is_granted` (`true` للمنح، `false` للمنع الصريح).

### 2. مجموعة الصلاحيات الأولية (`11` مفتاحاً)
- `orders.read`
- `orders.accept`
- `orders.reject`
- `orders.update_status`
- `catalog.manage_prices`
- `catalog.manage_inventory`
- `catalog.manage_promotions`
- `settlements.read`
- `reports.read`
- `users.manage`
- `permissions.manage`

### 3. قواعد التقييم والعزل ومنع القفل الذاتي
1. **`PLATFORM_SUPER_ADMIN`:** مرفوض دائماً (`403 Forbidden`) لجميع صلاحيات المستأجرين (حفظ عزل المنصة).
2. **`RESTAURANT_ADMIN` (مالك المطعم):** يمتلك جميع الصلاحيات الـ `11` افتراضياً على نطاق المستأجر، مع منع سحب `users.manage` أو `permissions.manage` من آخر مدير نشط (`Anti-Lockout Guard`).
3. **`BRANCH_SUPERVISOR`:** يمتلك `orders.read` افتراضياً **على الفروع المسندة إليه فقط (`user_branch_assignments`)**. لا تُطبَّق أي صلاحية إضافية (`user_permissions`) على فرع غير مسند للمستخدم؛ الوصول المباشر لأي فرع غير مصرح به يعيد `403 Forbidden`.
4. **أولوية التقييم:** المنح/المنع المخصّص على مستوى الفرع يتجاوز القاعدة العامة للمستأجر، والتي بدورها تتجاوز الافتراضي الخاص بالدور.
5. **العزل على مستوى المخطط:** يفرض `user_permissions` كلاً من `ENABLE + FORCE RLS` ومفاتيح `Composite Foreign Keys` (`tenant_id + user_id`, `tenant_id + branch_id`) لمنع أي ربط عابر للمستأجرين.
6. **التدقيق الأمني:** يُسجَّل كل منح أو منع أو إزالة صلاحية في جدول `security_audit_logs` القائم (دون إنشاء جدول تدقيق مكرر).

## الآثار والنتائج (Consequences)
- توافق خلفي كامل مع جميع المستخدمين والاختبارات الحالية (`RESTAURANT_ADMIN` و`BRANCH_SUPERVISOR`).
- إعادة استخدام `security_audit_logs` و`user_branch_assignments` و`deps.py` دون تكرار أنظمة المصادقة أو التدقيق.
- جاهزية فورية لتطبيق `require_permission(...)` في مسارات `S2 — Order Operations` وكل شرائح الكتالوج والعروض والتسويات والتقارير القادمة.
