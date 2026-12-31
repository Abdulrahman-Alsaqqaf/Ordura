import { PageHeader } from "@/components/layout/page_header";
import { AlertCircle, CheckCircle2, Plus, ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";
import type { TenantManageableRole } from "@/api/catalog_s5_types";
import { ErrorState } from "@/components/feedback/feedback_states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ModalDialog } from "@/components/ui/modal_dialog";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { get_role_label_ar } from "@/features/auth/role_utils";
import {
  use_permission_defs_query,
  use_user_admin_mutations,
  use_user_perms_query,
  use_users_query,
} from "@/features/catalog/use_catalog_s5_queries";
import { PasswordResetRequests } from "@/features/auth/password_reset_requests";
import { use_branches_query } from "@/features/orders/use_orders_queries";
import { cn } from "@/lib/cn";

const PERMISSION_GROUPS: readonly { readonly titleAr: string; readonly prefixes: readonly string[] }[] = [
  { titleAr: "الطلبات", prefixes: ["orders"] },
  { titleAr: "الأصناف والأسعار والعروض", prefixes: ["catalog", "menu", "promotions"] },
  { titleAr: "المستحقات", prefixes: ["settlements"] },
  { titleAr: "المستخدمون", prefixes: ["users", "permissions"] },
];

/**
 * **ORDURA Parallel Track — Users, `CASHIER` Role & Live `Toggle Permissions` Console (`/settings/users`)**
 * Connected strictly to `/api/v1/users` and `/api/v1/permissions/*` (`v1.1 §5.3`).
 */
export function UsersPermissionsPage() {
  const usersQuery = use_users_query();
  const defsQuery = use_permission_defs_query();
  const branchesQuery = use_branches_query();
  const mutations = use_user_admin_mutations();

  const users = usersQuery.data ?? [];
  const defs = defsQuery.data ?? [];
  const branches = branchesQuery.data ?? [];

  const [selectedUserId, setSelectedUserId] = useState<string | null>(null);
  const [scopeBranchId, setScopeBranchId] = useState("");
  const [banner, setBanner] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  // Create user modal
  const [createOpen, setCreateOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<TenantManageableRole>("CASHIER");
  const [pickedBranches, setPickedBranches] = useState<string[]>([]);

  useEffect(() => {
    if (users.length === 0) {
      setSelectedUserId(null);
      return;
    }
    if (!selectedUserId || !users.some((u) => u.id === selectedUserId)) {
      setSelectedUserId(users[0]!.id);
    }
  }, [users, selectedUserId]);

  const activeUser = users.find((u) => u.id === selectedUserId) ?? null;
  const userPermsQuery = use_user_perms_query(
    selectedUserId,
    scopeBranchId || undefined,
  );
  const effectiveSet = new Set(userPermsQuery.data?.effective_permissions ?? []);

  const handleCreateUser = async () => {
    setBanner(null);
    try {
      const created = await mutations.createUser.mutateAsync({
        email: email.trim(),
        full_name: fullName.trim(),
        password,
        role,
        branch_ids: pickedBranches,
      });
      setCreateOpen(false);
      setEmail("");
      setFullName("");
      setPassword("");
      setPickedBranches([]);
      setSelectedUserId(created.id);
      setBanner({ tone: "success", text: `تم إنشاء المستخدم ${created.full_name} بدور ${get_role_label_ar(created.role)}.` });
    } catch {
      setBanner({ tone: "error", text: "تعذّر إنشاء المستخدم (تحقق من البريد، ومن أن كلمة المرور 8 أحرف أو أكثر)." });
    }
  };

  const handleTogglePermission = async (permKey: string, nextGranted: boolean) => {
    if (!activeUser) return;
    setBanner(null);
    try {
      await mutations.upsertPermission.mutateAsync({
        userId: activeUser.id,
        payload: {
          permission_key: permKey as never,
          branch_id: scopeBranchId || null,
          is_granted: nextGranted,
        },
      });
      setBanner({
        tone: "success",
        text: `تم ${nextGranted ? "منح" : "منع"} صلاحية «${defs.find((d) => d.key === permKey)?.description_ar ?? permKey}».`,
      });
    } catch {
      setBanner({ tone: "error", text: "تعذّر تحديث الصلاحية. لا يمكنك إزالة صلاحية إدارة المستخدمين عن نفسك، ويجب أن يكون الفرع مسنداً للمستخدم." });
    }
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="المستخدمون والصلاحيات"
        description="من يدخل إلى حساب المطعم، وما يستطيع كل شخص فعله. أي تغيير يسري فوراً."
        actions={
          <Button type="button" variant="primary" size="sm" onClick={() => setCreateOpen(true)}>
            <Plus className="h-4 w-4" aria-hidden="true" />
            إضافة مستخدم
          </Button>
        }
      />

      <PasswordResetRequests />

      {banner ? (
        <div
          role={banner.tone === "error" ? "alert" : "status"}
          className={cn(
            "flex items-center gap-2 rounded-[var(--primitive-radius-sm)] border px-3 py-2 text-xs font-medium",
            banner.tone === "success"
              ? "border-[var(--color-status-success-border)] bg-[var(--color-status-success-bg)] text-[var(--color-status-success-fg)]"
              : "border-[var(--color-status-danger-border)] bg-[var(--color-status-danger-bg)] text-[var(--color-status-danger-fg)]",
          )}
        >
          {banner.tone === "success" ? (
            <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
          ) : (
            <AlertCircle className="h-4 w-4" aria-hidden="true" />
          )}
          <span>{banner.text}</span>
        </div>
      ) : null}

      {usersQuery.isPending ? (
        <Skeleton className="h-48 w-full" />
      ) : usersQuery.isError ? (
        <ErrorState
          title="لا تملك صلاحية إدارة المستخدمين"
          description="اطلب من مدير المطعم منحك صلاحية إدارة المستخدمين."
          onRetry={() => void usersQuery.refetch()}
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-[24rem_minmax(0,1fr)]">
          {/* Users list */}
          <section className="divide-y divide-[var(--color-border-subtle)] overflow-hidden rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)]">
            {users.map((u) => (
              <button
                key={u.id}
                type="button"
                onClick={() => {
                  setSelectedUserId(u.id);
                  setScopeBranchId("");
                }}
                className={cn(
                  "flex w-full items-center justify-between gap-2 p-3 text-start text-xs transition-colors cursor-pointer",
                  u.id === selectedUserId
                    ? "bg-[var(--color-bg-brand-subtle)]"
                    : "hover:bg-[var(--color-bg-canvas)]",
                )}
              >
                <div>
                  <p className="m-0 font-bold text-[var(--color-text-primary)]">{u.full_name}</p>
                  <p className="ltr-isolate m-0 text-right font-mono text-[11px] text-[var(--color-text-muted)]">
                    {u.email}
                  </p>
                </div>
                <Badge variant={u.role === "CASHIER" ? "orange" : u.role === "RESTAURANT_ADMIN" ? "brand" : "info"}>
                  {get_role_label_ar(u.role)}
                </Badge>
              </button>
            ))}
          </section>

          {/* Toggle Permissions Matrix */}
          <section className="space-y-3 rounded-[var(--comp-card-radius)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-4 text-xs">
            {!activeUser ? (
              <p className="m-0 text-[var(--color-text-muted)]">اختر مستخدماً لإدارة صلاحياته.</p>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--color-border-subtle)] pb-3">
                  <div>
                    <h2 className="m-0 flex items-center gap-1.5 text-sm font-bold">
                      <ShieldCheck className="h-4 w-4 text-[var(--color-text-brand)]" aria-hidden="true" />
                      صلاحيات {activeUser.full_name}
                    </h2>
                    <p className="m-0 text-[var(--color-text-muted)]">
                      {activeUser.role === "RESTAURANT_ADMIN"
                        ? "يصل إلى كل الفروع"
                        : `الفروع: ${
                            branches
                              .filter((b) => activeUser.assigned_branch_ids.includes(b.id))
                              .map((b) => b.name)
                              .join("، ") || "لم يُسند له أي فرع"
                          }`}
                    </p>
                  </div>
                  <Select
                    aria-label="نطاق الفرع للصلاحيات"
                    wrapperClassName="w-auto min-w-[11rem]"
                    value={scopeBranchId}
                    onChange={(e) => setScopeBranchId(e.target.value)}
                    className="h-8 text-xs"
                  >
                    <option value="">كل المطعم</option>
                    {branches
                      .filter((b) =>
                        activeUser.role === "RESTAURANT_ADMIN"
                          ? true
                          : activeUser.assigned_branch_ids.includes(b.id),
                      )
                      .map((b) => (
                        <option key={b.id} value={b.id}>
                          فرع: {b.name}
                        </option>
                      ))}
                  </Select>
                </div>

                {PERMISSION_GROUPS.filter(
                  // A cashier never sees the settlements, so there is nothing to grant.
                  (group) => activeUser.role !== "CASHIER" || !group.prefixes.includes("settlements"),
                ).map((group) => ({
                  ...group,
                  defs: defs.filter((d) => group.prefixes.includes(d.key.split(".")[0]!)),
                }))
                  .filter((group) => group.defs.length > 0)
                  .map((group) => (
                <div key={group.titleAr}>
                <h3 className="m-0 pt-2 text-xs font-bold text-[var(--color-text-secondary)]">
                  {group.titleAr}
                </h3>
                <div className="divide-y divide-[var(--color-border-subtle)]">
                  {group.defs.map((d) => {
                    const granted = effectiveSet.has(d.key);
                    return (
                      <div key={d.key} className="flex items-center justify-between gap-3 py-2.5">
                        <div>
                          <p className="m-0 font-semibold text-[var(--color-text-primary)]">
                            {d.description_ar}
                          </p>
                        </div>
                        <button
                          type="button"
                          role="switch"
                          aria-checked={granted}
                          aria-label={d.key}
                          disabled={mutations.upsertPermission.isPending}
                          onClick={() => void handleTogglePermission(d.key, !granted)}
                          title={granted ? "ممنوحة" : "ممنوعة"}
                          className={cn(
                            "relative h-6 w-11 shrink-0 cursor-pointer rounded-full border transition-colors duration-[var(--primitive-duration-normal)] after:absolute after:-inset-2.5 disabled:cursor-wait",
                            granted
                              ? "border-[var(--color-action-primary)] bg-[var(--color-action-primary)]"
                              : "border-[var(--color-border-control)] bg-[var(--color-bg-subtle)]",
                          )}
                        >
                          <span className="sr-only">{granted ? "ممنوحة" : "ممنوعة"}</span>
                          <span
                            aria-hidden="true"
                            className={cn(
                              "absolute top-1/2 start-0.5 size-4.5 -translate-y-1/2 rounded-full shadow-sm transition-transform duration-[var(--primitive-duration-normal)]",
                              granted
                                ? "-translate-x-5 bg-[var(--color-action-primary-fg)]"
                                : "bg-[var(--color-text-muted)]",
                            )}
                          />
                        </button>
                      </div>
                    );
                  })}
                </div>
                </div>
                  ))}
              </>
            )}
          </section>
        </div>
      )}

      <ModalDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        title="إضافة مستخدم جديد"
        description="أنشئ حساب كاشير أو مشرف فرع أو مدير مطعم وأسند له الفروع المسموح بها."
        footer={
          <>
            <Button type="button" variant="outline" size="sm" onClick={() => setCreateOpen(false)}>إلغاء</Button>
            <Button type="button" variant="primary" size="sm" isLoading={mutations.createUser.isPending} onClick={() => void handleCreateUser()}>إنشاء المستخدم</Button>
          </>
        }
      >
        <div className="space-y-3 text-xs">
          <div className="space-y-1">
            <Label htmlFor="usr-name">الاسم الكامل</Label>
            <Input id="usr-name" value={fullName} onChange={(e) => setFullName(e.target.value)} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="usr-email">البريد الإلكتروني</Label>
            <Input id="usr-email" dir="ltr" type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="usr-pass">كلمة المرور (8 أحرف على الأقل)</Label>
            <Input id="usr-pass" dir="ltr" type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="usr-role">الدور</Label>
            <Select id="usr-role" value={role} onChange={(e) => setRole(e.target.value as TenantManageableRole)}>
              <option value="CASHIER">كاشير</option>
              <option value="BRANCH_SUPERVISOR">مشرف فرع</option>
              <option value="RESTAURANT_ADMIN">مدير المطعم</option>
            </Select>
          </div>
          <div className="space-y-1">
            <p className="m-0 font-semibold">الفروع المسندة:</p>
            {branches.map((b) => (
              <label key={b.id} className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={pickedBranches.includes(b.id)}
                  onChange={(e) =>
                    setPickedBranches((prev) =>
                      e.target.checked ? [...prev, b.id] : prev.filter((id) => id !== b.id),
                    )
                  }
                />
                <span>{b.name}</span>
              </label>
            ))}
          </div>
        </div>
      </ModalDialog>
    </div>
  );
}
