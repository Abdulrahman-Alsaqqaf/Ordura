import { ChevronDown, KeyRound, LogOut } from "lucide-react";
import { type ReactNode, useRef, useState } from "react";
import { use_api_client } from "@/app/api_client_context";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown_menu";
import { use_auth } from "@/features/auth/auth_context";
import { PasswordDialog } from "@/features/auth/password_dialog";
import { get_role_label_ar } from "@/features/auth/role_utils";
import { cn } from "@/lib/cn";

export interface AccountMenuProps {
  /** Use `"rail"` inside a dark command bar. */
  readonly surface?: "default" | "rail";
  /** Extra badges under the role, e.g. the branches a supervisor covers. */
  readonly badges?: ReactNode;
  /** Extra `DropdownMenuItem`s shown above the password and sign-out items. */
  readonly children?: ReactNode;
}

/** The one place for everything about the signed-in account, in every shell. */
export function AccountMenu({ surface = "default", badges, children }: AccountMenuProps) {
  const { user, logout, isLoggingOut } = use_auth();
  const client = use_api_client();
  const [passwordOpen, setPasswordOpen] = useState(false);
  const wrapper = useRef<HTMLDivElement>(null);
  const isRail = surface === "rail";

  return (
    <div ref={wrapper} className="shrink-0">
      <DropdownMenu>
        <DropdownMenuTrigger
          aria-label="قائمة حساب المستخدم"
          className={cn(
            "min-h-11 rounded-[var(--primitive-radius-lg)] px-1.5 text-sm transition-colors sm:px-2",
            isRail
              ? "text-[var(--color-rail-fg)] hover:bg-[var(--color-rail-hover)]"
              : "border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-primary)] hover:border-[var(--color-border-control)] hover:bg-[var(--color-bg-subtle)]",
          )}
        >
          <Avatar name={user?.full_name} size="sm" tone="brand" />
          <span className="hidden max-w-[8.5rem] truncate text-xs font-semibold xl:inline">
            {user?.full_name ?? "—"}
          </span>
          <ChevronDown className="hidden h-3.5 w-3.5 opacity-70 sm:block" aria-hidden="true" />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-64">
          <div className="space-y-1.5 px-2.5 py-2">
            <div className="flex min-w-0 items-center gap-2.5">
              <Avatar name={user?.full_name} size="sm" tone="brand" />
              <div className="min-w-0 flex-1">
                <p className="m-0 truncate text-sm font-semibold text-[var(--color-text-primary)]">
                  {user?.full_name ?? "—"}
                </p>
                <p
                  dir="ltr"
                  title={user?.email ?? undefined}
                  className="m-0 truncate text-right font-mono text-xs text-[var(--color-text-muted)]"
                >
                  {user?.email ?? ""}
                </p>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-1.5 pt-1">
              <Badge variant="brand" dot>
                {get_role_label_ar(user?.role)}
              </Badge>
              {badges}
            </div>
          </div>
          <DropdownMenuSeparator />
          {children}
          {client.change_password ? (
            <DropdownMenuItem className="min-h-11" onClick={() => setPasswordOpen(true)}>
              <KeyRound className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>تغيير كلمة المرور</span>
            </DropdownMenuItem>
          ) : null}
          <DropdownMenuItem
            tone="destructive"
            className="min-h-11"
            disabled={isLoggingOut}
            onClick={() => void logout()}
          >
            <LogOut className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{isLoggingOut ? "جارٍ الخروج..." : "تسجيل الخروج"}</span>
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <PasswordDialog
        open={passwordOpen}
        onClose={() => {
          setPasswordOpen(false);
          wrapper.current?.querySelector<HTMLButtonElement>("[aria-haspopup=menu]")?.focus();
        }}
      />
    </div>
  );
}
