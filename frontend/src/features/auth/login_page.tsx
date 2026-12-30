import { zodResolver } from "@hookform/resolvers/zod";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Eye,
  EyeOff,
  Lock,
  Mail,
} from "lucide-react";
import { lazy, Suspense, useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { useLocation } from "react-router-dom";
import { z } from "zod";
import { is_api_error } from "@/api/api_error";
import { AUTH_ME_PATH } from "@/api/http_client";
import { use_api_client, use_runtime_env } from "@/app/api_client_context";
import { ThemeToggle } from "@/components/brand/theme_toggle";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { use_auth } from "@/features/auth/auth_context";
import type { LoginRedirectState } from "@/features/auth/route_guards";
import { BrandMotion } from "./brand_motion";
import { PasswordRecovery } from "./password_recovery";
import "./login.css";

const SanaaDemoLogin = __ORDURA_ENABLE_MOCK__
  ? lazy(() => import("@/mocks/sanaa_demo_login").then(({ SanaaDemoLogin }) => ({ default: SanaaDemoLogin })))
  : null;

const login_form_schema = z.object({
  email: z
    .string()
    .trim()
    .min(1, "يرجى إدخال البريد الإلكتروني.")
    .email("صيغة البريد الإلكتروني غير صالحة."),
  password: z.string().min(1, "يرجى إدخال كلمة المرور."),
});

type LoginFormValues = z.infer<typeof login_form_schema>;

function format_login_error_ar(error: unknown): string {
  if (is_api_error(error)) {
    if (error.status === 401) {
      return "البريد الإلكتروني أو كلمة المرور غير صحيحة، أو أن الحساب غير نشط.";
    }
    if (error.status === 429) {
      if (error.retryAfterSeconds !== null && error.retryAfterSeconds > 0) {
        return `تم تجاوز الحد المسموح من محاولات الدخول. يرجى الانتظار ${error.retryAfterSeconds} ثانية ثم المحاولة مجدداً.`;
      }
      return "تم تجاوز الحد المسموح من محاولات الدخول مؤقتاً. يرجى الانتظار ثم المحاولة مجدداً.";
    }
    if (error.status === 403) {
      if (error.endpoint === AUTH_ME_PATH) {
        return "حسابك غير نشط حالياً. يرجى التواصل مع مدير المطعم أو مسؤول المنصة.";
      }
      return "تعذّر التحقق من صلاحية مصدر الطلب. يرجى التأكد من الوصول عبر العنوان المعتمد.";
    }
    return error.userMessageAr;
  }
  return "حدث خطأ غير متوقع أثناء تسجيل الدخول. يرجى إعادة المحاولة.";
}

/** Sign-in for restaurant staff and the platform team. */
export function LoginPage() {
  const env = use_runtime_env();
  const api = use_api_client();
  const { login, notice, clear_notice } = use_auth();
  const location = useLocation();

  const [recovering, setRecovering] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [noticeDismissed, setNoticeDismissed] = useState(false);

  useEffect(() => {
    if (notice !== null) {
      setNoticeDismissed(false);
    }
  }, [notice]);

  const locationState = (location.state as LoginRedirectState | null) ?? null;
  const rawNotice = notice ?? locationState?.reason ?? null;
  const activeNotice = noticeDismissed ? null : rawNotice;

  const {
    register,
    handleSubmit,
    setValue,
    getValues,
    formState: { errors, isSubmitting },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(login_form_schema),
    defaultValues: {
      email: "",
      password: "",
    },
  });

  const onSubmit = async (values: LoginFormValues) => {
    setSubmitError(null);
    setNoticeDismissed(true);
    clear_notice();

    try {
      await login({
        email: values.email.trim(),
        password: values.password,
      });
    } catch (error) {
      setSubmitError(format_login_error_ar(error));
    }
  };

  return (
    <div
      dir="rtl"
      data-product="restaurant"
      className="login-layout"
    >
      <div className="login-panel">
        <ThemeToggle className="login-theme" />
        <main className="mx-auto flex w-full max-w-[26rem] flex-1 flex-col justify-center gap-6 py-8 sm:py-12">
          {recovering ? (
            <PasswordRecovery initialEmail={getValues("email")} onBack={() => setRecovering(false)} />
          ) : (
          <>
          <h1 className="m-0 text-[2rem] font-bold leading-snug text-[var(--color-text-primary)]">
            تسجيل الدخول
          </h1>

          {activeNotice === "session_expired" && !submitError ? (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-warning-border)] bg-[var(--color-status-warning-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-warning-fg)]"
            >
              <Clock className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <p className="m-0">انتهت صلاحية الجلسة. يرجى تسجيل الدخول مجدداً للمتابعة.</p>
            </div>
          ) : null}

          {activeNotice === "logged_out" && !submitError ? (
            <div
              role="status"
              className="flex items-start gap-2.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-success-fg)]"
            >
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <p className="m-0">تم تسجيل الخروج بنجاح.</p>
            </div>
          ) : null}

          <form onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-5">
            {SanaaDemoLogin && import.meta.env.PROD && env.dataMode === "mock" ? (
              <Suspense fallback={null}>
                <SanaaDemoLogin onSelect={(email, password) => {
                  setValue("email", email);
                  setValue("password", password);
                }} />
              </Suspense>
            ) : null}
            {submitError ? (
              <div
                role="alert"
                className="flex items-start gap-2.5 rounded-[var(--primitive-radius-sm)] border border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] p-3 text-xs leading-relaxed text-[var(--color-status-danger-fg)]"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <p className="m-0">{submitError}</p>
              </div>
            ) : null}

            <div className="space-y-1.5">
              <Label htmlFor="login-email">البريد الإلكتروني</Label>
              <div className="relative">
                {/* Physical right/left positioning paired with physical pr-9/pl-3 on dir="ltr" input */}
                <Mail
                  className="pointer-events-none absolute top-1/2 right-3 h-4 w-4 -translate-y-1/2 text-[var(--color-text-muted)]"
                  aria-hidden="true"
                />
                <Input
                  id="login-email"
                  type="email"
                  autoComplete="username"
                  enterKeyHint="next"
                  dir="ltr"
                  placeholder="name@restaurant.ye"
                  className="h-12 text-base pr-9 pl-3 text-left"
                  aria-invalid={Boolean(errors.email)}
                  aria-describedby={errors.email ? "login-email-error" : undefined}
                  disabled={isSubmitting}
                  {...register("email")}
                />
              </div>
              {errors.email ? (
                <p
                  id="login-email-error"
                  role="alert"
                  className="m-0 text-xs text-[var(--color-status-danger-fg)]"
                >
                  {errors.email.message}
                </p>
              ) : null}
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="login-password">كلمة المرور</Label>
              <div className="relative">
                {/* Physical right-3 (pr-9) lock icon, physical left-2 (pl-11) toggle button on dir="ltr" input */}
                <Lock
                  className="pointer-events-none absolute top-1/2 right-3 h-4 w-4 -translate-y-1/2 text-[var(--color-text-muted)]"
                  aria-hidden="true"
                />
                <Input
                  id="login-password"
                  type={showPassword ? "text" : "password"}
                  autoComplete="current-password"
                  enterKeyHint="go"
                  dir="ltr"
                  placeholder="••••••••"
                  className="h-12 text-base pr-9 pl-11 text-left"
                  aria-invalid={Boolean(errors.password)}
                  aria-describedby={errors.password ? "login-password-error" : undefined}
                  disabled={isSubmitting}
                  onKeyUp={(event) => setCapsLock(event.getModifierState("CapsLock"))}
                  {...register("password")}
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? "إخفاء كلمة المرور" : "إظهار كلمة المرور"}
                  aria-pressed={showPassword}
                  className="absolute top-1/2 left-0.5 grid size-11 place-items-center -translate-y-1/2 rounded-[var(--primitive-radius-sm)] p-1.5 text-[var(--color-text-muted)] hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] cursor-pointer"
                  disabled={isSubmitting}
                >
                  {showPassword ? (
                    <EyeOff className="h-4 w-4" aria-hidden="true" />
                  ) : (
                    <Eye className="h-4 w-4" aria-hidden="true" />
                  )}
                </button>
              </div>
              {errors.password ? (
                <p
                  id="login-password-error"
                  role="alert"
                  className="m-0 text-xs text-[var(--color-status-danger-fg)]"
                >
                  {errors.password.message}
                </p>
              ) : null}
              {capsLock ? (
                <p role="status" className="m-0 text-xs font-medium text-[var(--color-status-warning-fg)]">
                  زر الأحرف الكبيرة (Caps Lock) مفعّل.
                </p>
              ) : null}
            </div>

            <Button type="submit" className="min-h-12 w-full" size="lg" isLoading={isSubmitting}>
              {isSubmitting ? "جارٍ التحقق من البيانات..." : "تسجيل الدخول"}
            </Button>
          </form>
          {api.request_password_reset ? (
            <Button type="button" variant="ghost" className="min-h-11 self-center" onClick={() => setRecovering(true)}>
              نسيت كلمة المرور؟
            </Button>
          ) : null}
          </>
          )}
        </main>
      </div>
      <aside aria-label={`نبذة عن منصة ${env.appTitle}`} className="login-story">
        <div className="login-brand">
          <BrandMotion label={env.appTitle} busy={isSubmitting} />
          <p dir="ltr" aria-hidden="true" className="login-wordmark">
            {env.appTitle}
          </p>
        </div>
        <div className="login-copy">
          <h2>كل طلبات التوصيل في مكان واحد</h2>
          <p>يقبل الكاشير الطلب، فيصل المطبخ، وترى مبيعات كل فرع في آخر اليوم.</p>
        </div>
      </aside>
    </div>
  );
}
