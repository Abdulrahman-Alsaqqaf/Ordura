import { zodResolver } from "@hookform/resolvers/zod";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Eye,
  EyeOff,
  Loader2,
  Lock,
  Mail,
} from "lucide-react";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { useLocation } from "react-router-dom";
import { z } from "zod";
import { is_api_error } from "@/api/api_error";
import { AUTH_ME_PATH } from "@/api/http_client";
import { use_runtime_env } from "@/app/api_client_context";
import { OrduraLogo } from "@/components/brand/ordura_logo";
import { ThemeToggle } from "@/components/brand/theme_toggle";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { use_auth } from "@/features/auth/auth_context";
import type { LoginRedirectState } from "@/features/auth/route_guards";
import { cn } from "@/lib/cn";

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

interface WorkspaceSpotlight {
  readonly id: LoginWorkspaceId;
  readonly labelEn: string;
  readonly headlineAr: string;
  readonly descriptionAr: string;
  readonly activeBorderClass: string;
}

const WORKSPACE_SPOTLIGHTS: readonly WorkspaceSpotlight[] = [
  {
    id: "restaurant",
    labelEn: "ORDURA Restaurant",
    headlineAr: "كل طلبات التوصيل لمطعمك في مكان واحد.",
    descriptionAr:
      "وحّد طلبات شركات التوصيل، ونظّم قائمة الأصناف وروابط الفروع لكل مطعم بوضوح.",
    activeBorderClass: "border-[var(--ordura-primary-500)]",
  },
  {
    id: "cashier",
    labelEn: "ORDURA Cashier",
    headlineAr: "متابعة فواتير التوصيل بدقة واستقلالية كاملة.",
    descriptionAr:
      "استعرض طلبات قنوات التوصيل وحالاتها والتنبيهات التشغيلية بواجهة مخصصة منفصلة عن نقاط البيع.",
    activeBorderClass: "border-[var(--ordura-accent-500)]",
  },
  {
    id: "admin",
    labelEn: "Platform Admin",
    headlineAr: "إشراف مركزي معزول على صحة واستقرار المنصة.",
    descriptionAr:
      "راقب جاهزية النظام وتكامل القنوات ببيئة إدارية معزولة تماماً عن بيانات المطاعم.",
    activeBorderClass: "border-[var(--ordura-primary-500)]",
  },
];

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
      className="flex min-h-screen flex-col bg-[var(--color-bg-canvas)] lg:grid lg:grid-cols-12"
    >
      {/* Form Column (Clean Flat Surface) */}
      <div className="flex flex-1 flex-col justify-between border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-5 py-6 sm:px-10 sm:py-8 lg:col-span-6 lg:min-h-screen lg:border-e xl:px-16">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <OrduraLogo
            variant="full"
            size="md"
            product="restaurant"
            label={env.appTitle}
          />
          <ThemeToggle />
        </header>

        <main className="mx-auto flex w-full max-w-[25rem] flex-1 flex-col justify-center gap-6 py-8 sm:py-12">
          <div className="space-y-2">
            <h1 className="m-0 text-[1.75rem] font-bold leading-tight tracking-tight text-[var(--color-text-primary)]">
              تسجيل الدخول
            </h1>
            <p className="m-0 text-sm leading-relaxed text-[var(--color-text-secondary)]">
              أدخل بريدك الإلكتروني وكلمة المرور للوصول إلى مساحة عملك.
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

          <form onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-4">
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
                  className="pr-9 pl-3 text-left"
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
                  placeholder="••••••••••••"
                  className="pr-9 pl-11 text-left"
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
                  className="absolute top-1/2 left-2 -translate-y-1/2 rounded-[var(--primitive-radius-sm)] p-1.5 text-[var(--color-text-muted)] hover:bg-[var(--color-bg-subtle)] hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus-ring)] cursor-pointer"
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

            <Button type="submit" className="w-full" size="lg" disabled={isSubmitting}>
              {isSubmitting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  جارٍ التحقق من البيانات...
                </>
              ) : (
                "تسجيل الدخول"
              )}
            </Button>
          </form>
        </main>

        <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--color-border-subtle)] pt-4 text-xs text-[var(--color-text-muted)]">
          <span className="ltr-isolate font-semibold text-[var(--color-text-secondary)]">
            {env.appTitle}
          </span>
          <span>إدارة طلبات التوصيل للمطاعم</span>
        </footer>
      </div>

      {/* Architectural Navy Brand Column — Official Dark Lockup & Token-Driven Geometric Backdrop */}
      <aside
        aria-label="نبذة عن منصة ORDURA"
        className="relative flex flex-col justify-between overflow-hidden bg-[var(--color-rail-bg)] px-6 py-8 text-[var(--color-rail-fg)] sm:px-10 sm:py-10 lg:col-span-6 lg:min-h-screen lg:px-14 lg:py-12"
      >
        {/* Refined Geometric Backdrop (100% CSS Design Tokens, restrained Orange accent) */}
        <svg
          aria-hidden="true"
          viewBox="0 0 640 760"
          fill="none"
          preserveAspectRatio="xMidYMid slice"
          className="pointer-events-none absolute inset-0 h-full w-full"
        >
          {/* Soft brand sweep mirroring ORDURA Modern Brand System dark banner */}
          <path
            d="M-40 540 C130 440 310 470 460 390 C550 342 610 270 680 210 V800 H-40 Z"
            fill="var(--color-login-wave-fill)"
            fillOpacity="0.24"
          />
          <path
            d="M80 780 C210 620 400 560 660 440 V780 Z"
            fill="var(--color-login-wave-fill)"
            fillOpacity="0.18"
          />
          {/* Precision geometric flow arcs placed cleanly in lower & upper decorative zones */}
          <path
            d="M-10 730 C150 610 340 580 650 475"
            stroke="var(--color-login-arc-primary)"
            strokeOpacity="0.26"
            strokeWidth="1.5"
          />
          <path
            d="M90 770 C240 655 430 620 660 545"
            stroke="var(--color-login-arc-subtle)"
            strokeOpacity="0.12"
            strokeWidth="1"
          />
          <circle
            cx="520"
            cy="130"
            r="146"
            stroke="var(--color-login-arc-primary)"
            strokeOpacity="0.12"
            strokeWidth="1"
          />
          <circle
            cx="520"
            cy="130"
            r="92"
            stroke="var(--color-login-arc-subtle)"
            strokeOpacity="0.08"
            strokeWidth="1"
            strokeDasharray="4 8"
          />
          {/* Single restrained Orange accent vector placed clear of typography */}
          <path
            d="M72 676 L138 646"
            stroke="var(--color-login-accent-spark)"
            strokeOpacity="0.48"
            strokeWidth="2"
            strokeLinecap="round"
          />
          <circle
            cx="140"
            cy="645"
            r="3.25"
            fill="var(--color-login-accent-spark)"
            fillOpacity="0.72"
          />
        </svg>

        {/* Top Workspace Strip — ONLY the active item is highlighted (single clean row on all viewports) */}
        <nav
          aria-label="تجارب منصة ORDURA"
          className="relative z-10 flex items-center gap-x-4 overflow-x-auto border-b border-[var(--color-rail-border)] text-[0.72rem] sm:gap-x-6 sm:text-xs"
        >
          {WORKSPACE_SPOTLIGHTS.map((item) => {
            const isActive = item.id === activeWorkspace;
            return (
              <button
                key={item.id}
                type="button"
                aria-pressed={isActive}
                onClick={() => setActiveWorkspace(item.id)}
                className={cn(
                  "ltr-isolate shrink-0 whitespace-nowrap border-b-2 pb-2.5 font-sans tracking-[0.02em] transition-colors duration-[var(--primitive-duration-fast)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ordura-primary-500)] cursor-pointer",
                  isActive
                    ? cn("font-semibold text-[var(--color-rail-fg)]", item.activeBorderClass)
                    : "border-transparent font-medium text-[var(--color-rail-muted)] hover:text-[var(--color-rail-fg)]",
                )}
              >
                {item.labelEn}
              </button>
            );
          })}
        </nav>

        {/* Centered Hero Identity Lockup + Focused Message */}
        <div className="relative z-10 my-7 max-w-lg space-y-6 lg:my-auto lg:space-y-8">
          <div className="flex flex-col items-start gap-5">
            <OrduraLogo
              variant="full"
              tone="dark"
              size="lg"
              showTagline
              label={env.appTitle}
              className="sm:hidden"
              decorative
            />
            <OrduraLogo
              variant="full"
              tone="dark"
              size="xl"
              showTagline
              label={env.appTitle}
              className="hidden sm:inline-flex"
              decorative
            />
            {/* Restrained Orange accent rule (strictly limited highlight) */}
            <div className="flex items-center gap-2" aria-hidden="true">
              <span className="h-0.5 w-10 rounded-full bg-[var(--ordura-primary-500)]" />
              <span className="h-0.5 w-3 rounded-full bg-[var(--ordura-accent-500)]" />
            </div>
          </div>

          <div className="space-y-3">
            <h2 className="m-0 text-2xl font-bold leading-snug text-[var(--color-rail-fg)] sm:text-[1.75rem] lg:text-[2.125rem] lg:leading-[1.28]">
              {spotlight.headlineAr}
            </h2>
            <p className="m-0 max-w-md text-sm leading-relaxed text-[var(--color-rail-muted)] sm:text-[0.9375rem]">
              {spotlight.descriptionAr}
            </p>
          </div>
        </div>

        {/* Clean Structural Footer Accent */}
        <div className="relative z-10 flex items-center justify-between border-t border-[var(--color-rail-border)] pt-4 text-xs text-[var(--color-rail-muted)]">
          <span>منصة تشغيل وتكامل طلبات المطاعم</span>
          <span className="ltr-isolate font-mono text-[0.6875rem] opacity-80">
            RTL · YER · Asia/Aden
          </span>
        </div>
      </aside>
    </div>
  );
}
