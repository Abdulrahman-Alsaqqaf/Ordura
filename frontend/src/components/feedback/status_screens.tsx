import { ArrowRight, Compass, Loader2, LogOut, ShieldAlert } from "lucide-react";
import { Link } from "react-router-dom";
import { OrduraLogo } from "@/components/brand/ordura_logo";
import { BaseFrame } from "@/components/layout/base_frame";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";

export interface AuthLoadingScreenProps {
  readonly message?: string;
  readonly onRetry?: () => void;
}

export function AuthLoadingScreen({
  message = "جارٍ التحقق من حالة الجلسة...",
  onRetry,
}: AuthLoadingScreenProps) {
  return (
    <div
      dir="rtl"
      role="status"
      aria-live="polite"
      className="flex min-h-screen flex-col items-center justify-center gap-4 bg-[var(--color-bg-canvas)] p-6"
    >
      <OrduraLogo
        variant="app-mark"
        size="lg"
        decorative
        className="shadow-[var(--elevation-surface)]"
      />
      <div className="flex items-center gap-2 text-sm font-medium text-[var(--color-text-secondary)]">
        <Loader2 className="h-4 w-4 animate-spin text-[var(--color-text-brand)]" aria-hidden="true" />
        <span>{message}</span>
      </div>
      {onRetry ? (
        <Button type="button" variant="outline" onClick={onRetry}>
          إعادة المحاولة الآن
        </Button>
      ) : null}
    </div>
  );
}

export interface ForbiddenScreenProps {
  readonly title?: string;
  readonly description?: string;
  /** Pass `null` when the user's role has no valid home route (prevents circular redirect loop, MIN-2). */
  readonly homeHref?: string | null;
  readonly homeLabel?: string;
  readonly onLogout?: () => void;
  readonly isLoggingOut?: boolean;
}

export function ForbiddenScreen({
  title = "غير مصرّح بالوصول إلى هذه الصفحة",
  description = "صلاحيات حسابك الحالي لا تسمح بالوصول إلى هذا المسار. يمكنك العودة إلى الصفحة الرئيسية المتاحة لدورك أو تسجيل الخروج.",
  homeHref = "/",
  homeLabel = "العودة إلى الرئيسية",
  onLogout,
  isLoggingOut = false,
}: ForbiddenScreenProps) {
  return (
    <BaseFrame>
      <div className="flex min-h-[70vh] items-center justify-center">
        <Card className="w-full max-w-lg" role="alert">
          <CardHeader>
            <div className="mb-2 flex h-12 w-12 items-center justify-center rounded-full bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]">
              <ShieldAlert className="h-6 w-6" aria-hidden="true" />
            </div>
            <h1 className="text-lg font-bold leading-snug tracking-tight text-[var(--color-text-primary)]">
              {title}
            </h1>
            <CardDescription>{description}</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-3">
            {homeHref ? (
              <Button asChild variant="primary">
                <Link to={homeHref}>
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  {homeLabel}
                </Link>
              </Button>
            ) : null}
            {onLogout ? (
              <Button
                variant={homeHref ? "outline" : "primary"}
                onClick={onLogout}
                disabled={isLoggingOut}
              >
                <LogOut className="h-4 w-4" aria-hidden="true" />
                {isLoggingOut ? "جارٍ تسجيل الخروج..." : "تسجيل الخروج"}
              </Button>
            ) : null}
          </CardContent>
        </Card>
      </div>
    </BaseFrame>
  );
}

export interface NotFoundScreenProps {
  readonly homeHref?: string | null;
  readonly homeLabel?: string;
  readonly onLogout?: () => void;
  readonly isLoggingOut?: boolean;
}

export function NotFoundScreen({
  homeHref = "/",
  homeLabel = "العودة إلى الرئيسية",
  onLogout,
  isLoggingOut = false,
}: NotFoundScreenProps) {
  return (
    <BaseFrame>
      <div className="flex min-h-[70vh] items-center justify-center">
        <Card className="w-full max-w-lg">
          <CardHeader>
            <div className="mb-2 flex h-12 w-12 items-center justify-center rounded-full bg-[var(--color-bg-brand-subtle)] text-[var(--color-text-brand)]">
              <Compass className="h-6 w-6" aria-hidden="true" />
            </div>
            <h1 className="text-lg font-bold leading-snug tracking-tight text-[var(--color-text-primary)]">
              الصفحة المطلوبة غير موجودة
            </h1>
            <CardDescription>
              المسار الذي حاولت الوصول إليه غير متاح في واجهة ORDURA. تحقق من الرابط أو عد إلى
              الصفحة الرئيسية.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center gap-3">
            {homeHref ? (
              <Button asChild variant="primary">
                <Link to={homeHref}>
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  {homeLabel}
                </Link>
              </Button>
            ) : null}
            {onLogout ? (
              <Button
                variant={homeHref ? "outline" : "primary"}
                onClick={onLogout}
                disabled={isLoggingOut}
              >
                <LogOut className="h-4 w-4" aria-hidden="true" />
                {isLoggingOut ? "جارٍ تسجيل الخروج..." : "تسجيل الخروج"}
              </Button>
            ) : null}
          </CardContent>
        </Card>
      </div>
    </BaseFrame>
  );
}
