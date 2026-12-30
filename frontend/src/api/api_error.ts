export type ApiErrorCode =
  | "UNAUTHORIZED"
  | "FORBIDDEN"
  | "NOT_FOUND"
  | "CONFLICT"
  | "VALIDATION_ERROR"
  | "RATE_LIMITED"
  | "SERVICE_UNAVAILABLE"
  | "NETWORK_ERROR"
  | "INVALID_RESPONSE"
  | "BLOCKED_ENDPOINT"
  | "HTTP_ERROR";

export interface ValidationIssue {
  readonly location: readonly (string | number)[];
  readonly message: string;
  readonly type: string;
}

export interface ApiErrorOptions {
  readonly status: number | null;
  readonly code: ApiErrorCode;
  readonly endpoint: string;
  readonly detail?: string | null;
  readonly retryAfterSeconds?: number | null;
  readonly validationIssues?: readonly ValidationIssue[];
  readonly responseBody?: unknown;
  readonly userMessageAr?: string;
  readonly cause?: unknown;
}

const DEFAULT_ARABIC_MESSAGES: Readonly<Record<ApiErrorCode, string>> = {
  UNAUTHORIZED: "انتهت الجلسة أو أن بيانات التحقق غير صالحة. يرجى تسجيل الدخول مجدداً.",
  FORBIDDEN: "ليست لديك صلاحية لتنفيذ هذا الإجراء أو الوصول إلى هذا المورد.",
  NOT_FOUND: "المورد المطلوب غير موجود أو غير متاح ضمن نطاق حسابك.",
  CONFLICT: "تعارض في البيانات المطلوبة. يرجى مراجعة الحالة الحالية قبل المحاولة مجدداً.",
  VALIDATION_ERROR: "تعذر تنفيذ الطلب بسبب مدخلات غير صالحة. يرجى مراجعة الحقول.",
  RATE_LIMITED: "تم تجاوز الحد المسموح من المحاولات مؤقتاً. يرجى الانتظار ثم إعادة المحاولة.",
  SERVICE_UNAVAILABLE: "الخدمة غير متاحة مؤقتاً. يرجى المحاولة بعد قليل.",
  NETWORK_ERROR: "تعذر الاتصال بالخادم. يرجى التحقق من اتصال الشبكة وإعادة المحاولة.",
  INVALID_RESPONSE: "تعذّر قراءة استجابة الخادم، يُرجى المحاولة مجددًا.",
  BLOCKED_ENDPOINT: "هذا المسار مخصص لتكامل الشركاء الخارجيين ومحظور استدعاؤه من واجهة المتصفح.",
  HTTP_ERROR: "حدث خطأ غير متوقع أثناء معالجة الطلب.",
};

export class ApiError extends Error {
  readonly status: number | null;
  readonly code: ApiErrorCode;
  readonly endpoint: string;
  readonly detail: string | null;
  readonly retryAfterSeconds: number | null;
  readonly validationIssues: readonly ValidationIssue[];
  readonly responseBody: unknown;
  readonly userMessageAr: string;

  constructor(options: ApiErrorOptions) {
    const userMessageAr = options.userMessageAr ?? DEFAULT_ARABIC_MESSAGES[options.code];
    super(
      options.detail ? `[${options.code}] ${options.detail}` : `[${options.code}] ${userMessageAr}`,
      { cause: options.cause },
    );
    this.name = "ApiError";
    this.status = options.status;
    this.code = options.code;
    this.endpoint = options.endpoint;
    this.detail = options.detail ?? null;
    this.retryAfterSeconds = options.retryAfterSeconds ?? null;
    this.validationIssues = options.validationIssues ?? [];
    this.responseBody = options.responseBody;
    this.userMessageAr = userMessageAr;
  }
}

export function is_api_error(value: unknown): value is ApiError {
  return value instanceof ApiError;
}

/** The server could not answer for now, which says nothing about whether the session is valid. */
export function is_temporary_api_error(error: unknown): error is ApiError {
  return (
    is_api_error(error) &&
    (error.code === "NETWORK_ERROR" ||
      error.status === 408 ||
      error.status === 429 ||
      (error.status !== null && error.status >= 500))
  );
}

export function is_abort_error(error: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) {
    return true;
  }
  if (typeof DOMException !== "undefined" && error instanceof DOMException) {
    return error.name === "AbortError";
  }
  return error instanceof Error && error.name === "AbortError";
}

export function status_to_error_code(status: number): ApiErrorCode {
  switch (status) {
    case 401:
      return "UNAUTHORIZED";
    case 403:
      return "FORBIDDEN";
    case 404:
      return "NOT_FOUND";
    case 409:
      return "CONFLICT";
    case 422:
      return "VALIDATION_ERROR";
    case 429:
      return "RATE_LIMITED";
    case 503:
      return "SERVICE_UNAVAILABLE";
    default:
      return "HTTP_ERROR";
  }
}

function parse_retry_after(headerValue: string | null): number | null {
  if (!headerValue) {
    return null;
  }
  const trimmed = headerValue.trim();
  if (/^\d+$/.test(trimmed)) {
    const seconds = Number.parseInt(trimmed, 10);
    return Number.isFinite(seconds) && seconds >= 0 ? seconds : null;
  }
  const targetMs = Date.parse(trimmed);
  if (!Number.isNaN(targetMs)) {
    const deltaSeconds = Math.ceil((targetMs - Date.now()) / 1000);
    return Math.max(0, deltaSeconds);
  }
  return null;
}

function parse_error_body(body: unknown): {
  detail: string | null;
  validationIssues: readonly ValidationIssue[];
} {
  if (!body || typeof body !== "object") {
    return { detail: null, validationIssues: [] };
  }

  const record = body as Record<string, unknown>;
  const rawDetail = record.detail;

  if (typeof rawDetail === "string") {
    return { detail: rawDetail, validationIssues: [] };
  }

  if (Array.isArray(rawDetail)) {
    const issues: ValidationIssue[] = [];
    for (const item of rawDetail) {
      if (item && typeof item === "object") {
        const entry = item as Record<string, unknown>;
        const loc = Array.isArray(entry.loc)
          ? entry.loc.filter(
              (part): part is string | number =>
                typeof part === "string" || typeof part === "number",
            )
          : [];
        const msg = typeof entry.msg === "string" ? entry.msg : "Invalid input";
        const type = typeof entry.type === "string" ? entry.type : "validation_error";
        issues.push({ location: loc, message: msg, type });
      }
    }
    const summary = issues.map((issue) => issue.message).join("; ") || null;
    return { detail: summary, validationIssues: issues };
  }

  return { detail: null, validationIssues: [] };
}

export function create_api_error_from_response(
  response: Response,
  endpoint: string,
  body: unknown,
): ApiError {
  const code = status_to_error_code(response.status);
  const { detail, validationIssues } = parse_error_body(body);
  const retryAfterSeconds =
    response.status === 429 ? parse_retry_after(response.headers.get("Retry-After")) : null;

  return new ApiError({
    status: response.status,
    code,
    endpoint,
    detail,
    retryAfterSeconds,
    validationIssues,
    responseBody: body,
  });
}

export function create_network_api_error(endpoint: string, cause?: unknown): ApiError {
  return new ApiError({
    status: null,
    code: "NETWORK_ERROR",
    endpoint,
    cause,
  });
}

export function create_invalid_response_error(
  endpoint: string,
  detail: string,
  status: number | null = 200,
  cause?: unknown,
): ApiError {
  return new ApiError({
    status,
    code: "INVALID_RESPONSE",
    endpoint,
    detail,
    cause,
  });
}

export function create_blocked_endpoint_error(endpoint: string): ApiError {
  return new ApiError({
    status: 403,
    code: "BLOCKED_ENDPOINT",
    endpoint,
    detail: `Browser access to ingestion endpoint "${endpoint}" is forbidden by architecture policy.`,
  });
}
