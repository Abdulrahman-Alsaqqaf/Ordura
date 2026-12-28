import { zodResolver } from "@hookform/resolvers/zod";
import {
  AlertCircle,
  ArrowLeft,
  Store,
  ReceiptText,
  PanelsTopLeft,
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
import { use_runtime_env } from "@/app/api_client_context";
import { OrduraLogo } from "@/components/brand/ordura_logo";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { use_auth } from "@/features/auth/auth_context";
import type { LoginRedirectState } from "@/features/auth/route_guards";
import { DeliveryScene } from "./delivery_scene";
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

type LoginWorkspaceId = "restaurant" | "cashier" | "admin";

const WORKSPACE_SPOTLIGHTS = [
  {
    id: "restaurant", label: "المطعم", icon: Store,
    title: "طلبات مطعمك في مكان واحد",
    detail: "تابع طلبات التوصيل من كل الشركات، وأدر قوائم فروعك وأسعارها.",
  },
  {
    id: "cashier", label: "الكاشير", icon: ReceiptText,
    title: "من استلام الطلب إلى تسليمه",
    detail: "راجع تفاصيل كل طلب وتابع حالته مع فريقك لحظة بلحظة.",
  },
  {
    id: "admin", label: "إدارة المنصة", icon: PanelsTopLeft,
    title: "نظرة شاملة على المنصة",
    detail: "راقب جاهزية الخدمات واتصال المطاعم بشركات التوصيل.",
  },
] as const;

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

/**
 * Refined, distraction-free Login experience following the official ORDURA Modern Brand System.
 * 100% Design-Token-driven (zero hardcoded hex values), zero Quick Login shortcuts, and zero marketing filler.
 */
export function LoginPage() {
  const env = use_runtime_env();
  const { login, notice, clear_notice } = use_auth();
  const location = useLocation();

  const [activeWorkspace, setActiveWorkspace] = useState<LoginWorkspaceId>("restaurant");
  const [showPassword, setShowPassword] = useState(false);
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
  const spotlight =
    WORKSPACE_SPOTLIGHTS.find((item) => item.id === activeWorkspace) ?? WORKSPACE_SPOTLIGHTS[0]!;

  const {
    register,
    handleSubmit,
    setValue,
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
        <main className="mx-auto flex w-full max-w-[26rem] flex-1 flex-col justify-center gap-6 py-8 sm:py-12">
          <OrduraLogo
            variant="full"
            size="lg"
            showTagline
            product="restaurant"
            label={env.appTitle}
            className="mb-3 self-start max-w-full"
          />
          <div className="space-y-2">
            <h1 className="m-0 text-[2rem] font-bold leading-snug text-[var(--color-text-primary)]">
              تسجيل الدخول
            </h1>
            <p className="m-0 text-sm leading-relaxed text-[var(--color-text-secondary)]">
              أدخل بيانات حسابك للوصول إلى مساحة عملك.
            </p>
          </div>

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
                  autoComplete="email"
                  dir="ltr"
                  placeholder="name@restaurant.ye"
                  className="h-12 rounded-xl text-base pr-9 pl-3 text-left"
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
                  dir="ltr"
                  placeholder="••••••••"
                  className="h-12 rounded-xl text-base pr-9 pl-11 text-left"
                  aria-invalid={Boolean(errors.password)}
                  aria-describedby={errors.password ? "login-password-error" : undefined}
                  disabled={isSubmitting}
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
            </div>

            <Button type="submit" className="group min-h-12 w-full rounded-xl" size="lg" isLoading={isSubmitting}>
              {isSubmitting ? "جارٍ التحقق من البيانات..." : "تسجيل الدخول"}
              {!isSubmitting && <ArrowLeft aria-hidden="true" className="size-5 motion-safe:transition-transform motion-safe:group-hover:-translate-x-1" />}
            </Button>
          </form>
          {import.meta.env.PROD && env.dataMode === "live" && (
            <a className="mt-5 block text-center text-sm underline underline-offset-4" href="/demo/">
              استكشف بيانات ٧ مطاعم في نسخة العرض المنفصلة
            </a>
          )}
        </main>

      </div>
      <aside aria-label="نبذة عن منصة ORDURA" className="login-story">
        <DeliveryScene />
        <div key={spotlight.id} aria-live="polite" className="login-copy animate-ordura-fade-in">
          <h2>{spotlight.title}</h2>
          <p>{spotlight.detail}</p>
        </div>
        <nav aria-label="تجارب منصة ORDURA">
          {WORKSPACE_SPOTLIGHTS.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              aria-pressed={id === activeWorkspace}
              onClick={() => setActiveWorkspace(id)}
            >
              <Icon aria-hidden="true" className="size-4" />
              {label}
            </button>
          ))}
        </nav>
      </aside>
    </div>
  );
}
