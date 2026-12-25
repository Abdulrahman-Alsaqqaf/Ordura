import { AlertTriangle, RotateCcw } from "lucide-react";
import { Component, type ErrorInfo, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export interface ErrorBoundaryProps {
  readonly children: ReactNode;
  readonly fallback?: ReactNode;
  readonly onReset?: () => void;
}

interface ErrorBoundaryState {
  readonly hasError: boolean;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  override componentDidCatch(_error: Error, _errorInfo: ErrorInfo): void {
    // Intentionally suppress raw stack trace display in UI to avoid leaking internals.
  }

  private handleReset = (): void => {
    this.setState({ hasError: false });
    this.props.onReset?.();
  };

  override render(): ReactNode {
    if (this.state.hasError) {
      if (this.props.fallback) {
        return this.props.fallback;
      }

      return (
        <div
          dir="rtl"
          role="alert"
          className="flex min-h-screen items-center justify-center bg-[var(--color-bg-canvas)] p-6"
        >
          <Card className="w-full max-w-lg">
            <CardHeader>
              <div className="mb-2 flex h-11 w-11 items-center justify-center rounded-full bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]">
                <AlertTriangle className="h-5 w-5" aria-hidden="true" />
              </div>
              <CardTitle>حدث خطأ غير متوقع في واجهة التطبيق</CardTitle>
              <CardDescription>
                تعذّر عرض هذه الشاشة حالياً. يمكنك إعادة المحاولة دون فقدان إعدادات النظام.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-3">
              <Button onClick={this.handleReset}>
                <RotateCcw className="h-4 w-4" aria-hidden="true" />
                إعادة المحاولة
              </Button>
            </CardContent>
          </Card>
        </div>
      );
    }

    return this.props.children;
  }
}
