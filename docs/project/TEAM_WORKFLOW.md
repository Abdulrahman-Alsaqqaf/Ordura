# ميثاق عمل وتعاون الفريق (Team Workflow & Git Collaboration)
> **دليل التعاون الهندسي وإدارة التطوير الجماعي لخمسة أعضاء**  
> **الإصدار:** 1.0.0 | **الفرع المستهدف:** `main` | **نظام إدارة المهام:** GitHub Issues & Pull Requests

---

## 1. توزيع المسؤوليات وملكيات الوحدات بين الأعضاء الخمسة

تم توزيع مجالات العمل بين أعضاء الفريق الخمسة بتوازن يغطي المكونات الخمسة للمنصة وواجهتها الأمامية وجودتها:

```
┌────────────────────────────────────────────────────────────────────────┐
│                        توزيع الأدوار الهندسية                          │
├────────────────────────────────────────────────────────────────────────┤
│ • العضو 1 (Integration Lead): Component 1 — Ingestion & Adapters      │
│ • العضو 2 (Database & Security Lead): Component 3 — DB, IAM & RLS      │
│ • العضو 3 (Frontend & Analytics Lead): Component 4 & React Dashboard  │
│ • العضو 4 (Pipeline & ML Lead): Component 2 & Component 5 (ML Engine)  │
│ • العضو 5 (QA & DevOps Lead): Testing, CI Automation & Auditing        │
└────────────────────────────────────────────────────────────────────────┘
```

| العضو | الدور والمسؤولية الرئيسية | نطاق الملفات والمكونات المعنية |
| :--- | :--- | :--- |
| **العضو 1: مسؤول التكامل والـ Ingestion** | **Data Integration & Standardization Lead**<br>• بناء بوابات استقبال الـ Webhooks لشركات التوصيل.<br>• تطوير المحولات المعزولة (`Partner Adapters`).<br>• توحيد الحمولات إلى `CanonicalOrderDTO`. | `backend/app/api/v1/ingest/`<br>`backend/app/adapters/`<br>`backend/app/schemas/canonical.py` |
| **العضو 2: مسؤول قواعد البيانات والأمان** | **Database, IAM & Security Lead**<br>• تصميم نماذج SQLAlchemy وإدارة ترحيلات Alembic.<br>• تطبيق عزل المستأجرين عبر PostgreSQL RLS.<br>• إدارة المفاتيح والتشفير وحماية Composite Foreign Keys. | `backend/app/models/`<br>`alembic/`<br>`backend/app/core/database.py`<br>`backend/app/services/auth.py` |
| **العضو 3: مسؤول الواجهة والتحليلات** | **Frontend Dashboard & Analytics UI Lead**<br>• تطوير الواجهة الأمامية بـ React و TypeScript.<br>• ربط الرسوم البيانية وشاشات الفروع والمطاعم.<br>• تصميم واجهات استهلاك التحليلات في الـ Backend. | `frontend/` (React + TypeScript)<br>`backend/app/api/v1/analytics/`<br>`backend/app/services/analytics.py` |
| **العضو 4: مسؤول خط المعالجة والذكاء الاصطناعي** | **Data Pipeline & Machine Learning Lead**<br>• محرك تسوية الحالات ومنع ارتدادها (`ADR-004`).<br>• معالجة البيانات باستخدام Pandas.<br>• بناء نموذج التنبؤ بالطلب والتوصيات بـ Scikit-learn. | `backend/app/services/state_engine.py`<br>`backend/app/services/ml_engine.py`<br>`backend/app/ml/` |
| **العضو 5: مسؤول الجودة والاختبارات والـ DevOps** | **QA, Testing & DevOps Lead**<br>• كتابة اختبارات التكامل والأداء عبر pytest و httpx.<br>• تصميم وضبط سير عمل الـ CI/CD (GitHub Actions).<br>• مراجعة الجودة ومراقبة التغطية والتدقيق الأمني. | `tests/`<br>`.github/workflows/`<br>`pytest.ini`<br>`requirements.txt` |

---

## 2. استراتيجية الفروع وإدارة الكود في Git (Branching Strategy)

### أ. حماية الفرع الرئيسي (`main`):
* يُعد الفرع `main` هو الفرع الإنتاجي المستقر، وهو **محمي تماماً (Protected Branch)**.
* **يُحظر منعاً باتاً الدفع المباشر (`Direct Push`) إلى `main`** من قِبل أي عضو أو وكيل ذكاء اصطناعي.
* كافة التعديلات تدخل حصرياً عبر **Pull Requests (PRs)** معتمدة ومجتازة للاختبارات.

### ب. قواعد تسمية فروع العمل (Branch Naming Standards):
* **الميزات الجديدة:** `feat/<component>-<short-description>`  
  *(مثال: `feat/ingest-partner-a-webhook`, `feat/auth-rls-policies`, `feat/ml-demand-model`)*
* **إصلاح الأخطاء:** `fix/<issue-number>-<short-description>`  
  *(مثال: `fix/12-deduplication-hash-window`)*
* **الوثائق والمعمارية:** `docs/<topic>`  
  *(مثال: `docs/adr-006-webhook-signature`)*
* **إعادة الهيكلة والتحسين:** `refactor/<target>`  
  *(مثال: `refactor/adapter-base-class`)*

---

## 3. دورة حياة الـ Pull Request ومراجعة الكود (PR & Code Review)

### أ. مواصفات الـ Pull Request:
1. **الشرائح الرأسية الصغيرة (Thin Slices):** يجب أن يغطي الـ PR مهمة واحدة محددة وقابلة للاختبار المستقل (تجنب الـ PRs الضخمة التي تلمس عشرات الملفات غير المترابطة).
2. **قالب الـ PR الموحد:** يجب أن يوضح وصف الـ PR:
   - **الهدف (Purpose):** المشكلة أو الميزة التي يعالجها ورقم الـ Issue المرتبط.
   - **التغييرات (Changes):** قائمة بالملفات والدوال الجديدة أو المعدلة.
   - **كيفية الاختبار (Testing):** الأمر المستخدم لتشغيل الاختبارات ونتيجتها.
   - **الوثائق المحدثة (Docs):** تأكيد تحديث `PROJECT_STATUS.md` والوثائق المعنية.

### ب. معايير مراجعة الكود (Code Review Rules):
* **الموافقة الإلزامية:** يتطلب كل PR موافقة واحدة على الأقل (`1 Approving Review`) من عضو آخر قبل الدمج.
* **قائمة التحقق للمراجع (Reviewer Checklist):**
  - [ ] **عزل المستأجرين والأمان:** هل يحترم الكود سياسات RLS ولا يتسرب أي `tenant_id`؟
  - [ ] **القيود المركبة:** هل تم استخدام Composite Foreign Keys لروابط المستخدمين والفروع؟
  - [ ] **الاختبارات الآلية:** هل يحتوي الـ PR على اختبارات جديدة؟ وهل تجتاز كافة الاختبارات المحلية بنجاح؟
  - [ ] **قاعدة البيانات:** في حال وجود ترحيل جديد، هل يحتوي على دالة `downgrade()` قابلة للتراجع دون فقدان بيانات غير مقصود؟
  - [ ] **الأسرار والبيانات الحساسة:** التأكد من عدم رفع أي مفاتيح أو أسرار أو تعديل على `.env.example` بقيم حقيقية.

---

## 4. بروتوكول حل التعارضات وترحيلات قاعدة البيانات (Conflict Resolution)

1. **التحديث المستمر من `main`:**
   يجب على كل عضو تحديث فرع العمل الخاص به بانتظام لتفادي تباعد الفروع عبر:
   ```powershell
   git fetch origin
   git merge origin/main
   # أو git rebase origin/main
   ```
2. **منع تشعب ترحيلات Alembic (Preventing Split Migration Heads):**
   - إذا قام عضوان بإنشاء ترحيل لقاعدة البيانات في نفس الوقت، سينتج رأسان لـ Alembic (`Multiple heads present`).
   - يُلزم العضو الذي يدمج أخيراً بحل التشعب محلياً قبل دمج الـ PR عبر أمر الدمج:
     ```powershell
     .\venv\Scripts\alembic merge heads -m "merge conflicting heads"
     ```
   - التحقق من تطبيق الترحيل والرجوع عنه محلياً بنجاح قبل طلب الدمج.

---

## 5. قواعد العمل المشترك مع وكلاء الذكاء الاصطناعي (AI Agent Collaboration)

عند استخدام أي عضو لوكيل ذكاء اصطناعي (مثل Antigravity أو Claude Code):
1. يجب على العضو توجيه الوكيل لقراءة [`AGENTS.md`](../../AGENTS.md) و [`docs/project/PROJECT_STATUS.md`](./PROJECT_STATUS.md) أولاً.
2. يُحظر على الوكيل إنشاء أو تنفيذ ترحيلات Alembic تلقائياً دون أمر صريح من المطور ومراجعة لنموذج البيانات.
3. يُلزم الوكيل بتشغيل الاختبارات عبر `pytest` والتأكد من نجاحها بالكامل قبل تسليم التعديل.
4. يجب تحديث ملف `PROJECT_STATUS.md` لتوثيق ما تم إنجازه بدقة.

---

## 6. سياسة تسمية الملفات والمجلدات (Repository Naming Standard)

يلتزم جميع أعضاء الفريق الخمسة بسياسة التسمية الرسمية الموحدة الموثقة في [`docs/standards/naming_conventions.md`](../standards/naming_conventions.md) عند إنشاء أي ملف أو مجلد جديد:
1. اعتماد `lowercase_snake_case` للملفات والمجلدات الجديدة مع احترام الاستثناءات الموثقة في السياسة (مثل `README.md`, `AGENTS.md`, `ADR-###-...`, وقوالب ترحيلات Alembic).
2. إجراء الفحص القبلي قبل الإنشاء لمنع التكرار أو التسميات العشوائية مثل `(1)` أو `final_final`.
3. عدم إعادة تسمية الملفات القائمة أو المجمدة دون تفويض صريح وتحديث جميع المراجع والروابط المتأثرة.

