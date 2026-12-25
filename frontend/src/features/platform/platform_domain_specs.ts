export interface PlatformDomainSpec {
  readonly titleAr: string;
  readonly descriptionAr: string;
  readonly tables: readonly string[];
  readonly requiredEndpoints: readonly string[];
  readonly securityNoteAr: string;
}

export const PLATFORM_DOMAIN_SPECS = {
  tenants: {
    titleAr: "المستأجرون والفروع",
    descriptionAr: "إدارة كيانات المطاعم والفروع وحالة التفعيل دون كشف طلبات المستأجر الخاصة.",
    tables: ["tenants", "branches", "users", "user_branch_assignments"],
    requiredEndpoints: [
      "GET /api/v1/admin/tenants",
      "PATCH /api/v1/admin/tenants/{tenant_id}",
      "GET /api/v1/admin/tenants/{tenant_id}/branches",
    ],
    securityNoteAr:
      "تتطلب هذه الشاشة مسار Admin Backend مخصص مع سياق RLS إداري صريح وتسجيل إجباري في security_audit_logs.",
  },
  integrations: {
    titleAr: "الشركاء والتكاملات",
    descriptionAr: "متابعة إعدادات شركات التوصيل وإصدارات تعيين الحالات وحالة التكاملات.",
    tables: [
      "delivery_partners",
      "integrations",
      "source_configs",
      "source_status_mapping_versions",
    ],
    requiredEndpoints: [
      "GET /api/v1/admin/partners",
      "GET /api/v1/admin/integrations",
      "GET /api/v1/admin/sources/{source_id}/config",
    ],
    securityNoteAr:
      "تُحظر أي استجابات تعرض أسرار التكامل أو مفاتيح التوقيع؛ كما يبقى بروتوكول التوقيع الإنتاجي غير مفعّل بعد.",
  },
  queue: {
    titleAr: "طابور المعالجة",
    descriptionAr: "مراقبة مراحل PARSE_RAW وAPPLY_EVENT وحلقات الصيانة Reaper / Releaser / Sweeper.",
    tables: ["raw_events", "processing_jobs", "job_attempt_history"],
    requiredEndpoints: [
      "GET /api/v1/admin/jobs",
      "GET /api/v1/admin/jobs/{job_id}",
      "GET /api/v1/admin/raw-events/{raw_event_id}",
    ],
    securityNoteAr:
      "تُخفى الحمولات الخام (raw_payload) وبيانات PII في أي معاينة مستقبلية، ولا توجد أدوات Replay يدوية في العقد الحالي.",
  },
  audit: {
    titleAr: "سجل التدقيق الأمني",
    descriptionAr: "استعراض السجل التراكمي غير القابل للتعديل للأحداث الأمنية والإدارية.",
    tables: ["security_audit_logs"],
    requiredEndpoints: ["GET /api/v1/admin/audit-logs"],
    securityNoteAr:
      "جدول Append-Only يحفظ نوع الفاعل والإجراء والمورد والحالة دون كشف رموز الجلسات أو كلمات المرور.",
  },
} as const satisfies Record<string, PlatformDomainSpec>;
