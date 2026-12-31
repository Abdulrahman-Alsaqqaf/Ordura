import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { CurrentUserResponse } from "@/api/api_types";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { EmptyState } from "@/components/feedback/empty_state";
import { ErrorState, LoadingState } from "@/components/feedback/feedback_states";
import {
  Avatar,
  Badge,
  Button,
  ConfirmationDialog,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  get_avatar_initials,
  Input,
  Select,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Textarea,
  ToastProvider,
  Tooltip,
  use_toast,
} from "@/components/ui";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

const ALPHA_SUPERVISOR_USER: CurrentUserResponse = {
  id: MOCK_IDS.userAlphaSupervisor,
  tenant_id: MOCK_IDS.tenantAlpha,
  tenant_name: "مطعم ألفا للبرجر",
  email: "supervisor@ordura.example",
  full_name: "سارة مشرفة الفرع",
  role: "BRANCH_SUPERVISOR",
  is_active: true,
  assigned_branch_ids: [MOCK_IDS.branchAlpha01],
};

function ToastHarness() {
  const { push_toast } = use_toast();
  return (
    <div>
      <button
        type="button"
        onClick={() =>
          push_toast({ title: "تم الحفظ", description: "تم تحديث البيانات.", tone: "success", durationMs: 0 })
        }
      >
        show-success
      </button>
      <button
        type="button"
        onClick={() =>
          push_toast({ title: "فشل الاتصال", tone: "error", durationMs: 0 })
        }
      >
        show-error
      </button>
    </div>
  );
}

describe("F5.2 — Shared UI Primitives & Modern AppShell", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.setAttribute("dir", "rtl");
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("supports Button loading/accent states, Input/Textarea/Select controls, and Badge dot/orange variants", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();

    render(
      <div>
        <Button variant="accent">إجراء إبراز</Button>
        <Button isLoading>جارٍ الحفظ</Button>
        <Input aria-label="حقل نصي" aria-invalid="true" placeholder="أدخل النص" />
        <Textarea aria-label="ملاحظات" placeholder="أضف ملاحظة" />
        <Select aria-label="اختر الفرع" defaultValue="b1" onChange={(e) => onSelect(e.target.value)}>
          <option value="b1">فرع العليا</option>
          <option value="b2">فرع الملقا</option>
        </Select>
        <Badge variant="orange" dot>
          إشارة العلامة
        </Badge>
        <Badge variant="warning" dot>
          تنبيه جودة
        </Badge>
      </div>,
    );

    const loadingBtn = screen.getByRole("button", { name: /جارٍ الحفظ/i });
    expect(loadingBtn).toBeDisabled();
    expect(loadingBtn).toHaveAttribute("aria-busy", "true");
    expect(screen.getByRole("button", { name: /إجراء إبراز/i })).toBeEnabled();
    expect(screen.getByLabelText("حقل نصي")).toHaveAttribute("aria-invalid", "true");

    await user.type(screen.getByLabelText("ملاحظات"), "اختبار");
    expect(screen.getByLabelText("ملاحظات")).toHaveValue("اختبار");

    await user.selectOptions(screen.getByLabelText("اختر الفرع"), "b2");
    expect(onSelect).toHaveBeenCalledWith("b2");

    expect(screen.getByText("إشارة العلامة")).toBeInTheDocument();
    expect(screen.getByText("تنبيه جودة")).toBeInTheDocument();
  });

  it("renders Avatar initials accurately for Arabic and Latin names and manages Tooltip via hover/focus/Escape", async () => {
    const user = userEvent.setup();
    expect(get_avatar_initials("سارة أحمد")).toBe("س");
    expect(get_avatar_initials("Ali Hassan")).toBe("AH");
    expect(get_avatar_initials("")).toBe("؟");

    render(
      <div>
        <Avatar name="سارة أحمد" decorative={false} />
        <Tooltip content="إرشاد سريع" side="end">
          <button type="button">زر بمعلومة</button>
        </Tooltip>
      </div>,
    );

    expect(screen.getByRole("img", { name: "سارة أحمد" })).toBeInTheDocument();

    const trigger = screen.getByRole("button", { name: "زر بمعلومة" });
    await user.tab();
    expect(trigger).toHaveFocus();
    const tip = await screen.findByRole("tooltip");
    expect(tip).toHaveTextContent("إرشاد سريع");
    expect(trigger).toHaveAttribute("aria-describedby", tip.id);

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("supports keyboard roving focus & Escape restoration in DropdownMenu and RTL Arrow keys in Tabs", async () => {
    const user = userEvent.setup();
    const onItem = vi.fn();

    render(
      <div dir="rtl">
        <DropdownMenu>
          <DropdownMenuTrigger>خيارات</DropdownMenuTrigger>
          <DropdownMenuContent>
            <DropdownMenuItem onClick={onItem}>عنصر أول</DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem tone="destructive">حذف</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>

        <Tabs defaultValue="first" variant="underline">
          <TabsList aria-label="تبويبات تجريبية">
            <TabsTrigger value="first">الأول</TabsTrigger>
            <TabsTrigger value="second">الثاني</TabsTrigger>
          </TabsList>
          <TabsContent value="first">محتوى الأول</TabsContent>
          <TabsContent value="second">محتوى الثاني</TabsContent>
        </Tabs>
      </div>,
    );

    const menuTrigger = screen.getByRole("button", { name: "خيارات" });
    await user.click(menuTrigger);
    const firstItem = screen.getByRole("menuitem", { name: "عنصر أول" });
    expect(firstItem).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("menuitem", { name: "حذف" })).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(menuTrigger).toHaveFocus();

    await user.click(menuTrigger);
    await user.click(screen.getByRole("menuitem", { name: "عنصر أول" }));
    expect(onItem).toHaveBeenCalledTimes(1);

    const tab1 = screen.getByRole("tab", { name: "الأول" });
    const tab2 = screen.getByRole("tab", { name: "الثاني" });
    tab1.focus();
    await user.keyboard("{ArrowLeft}");
    expect(tab2).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("محتوى الثاني")).toBeInTheDocument();
    await user.keyboard("{ArrowRight}");
    expect(tab1).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("محتوى الأول")).toBeInTheDocument();
  });

  it("renders accessible Toast notifications, ConfirmationDialog pending guard, and unified Feedback states", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const onOpenChange = vi.fn();
    const onRetry = vi.fn();

    const { rerender } = render(
      <ToastProvider>
        <ToastHarness />
        <LoadingState variant="inline" message="جارٍ التحميل..." />
        <LoadingState variant="skeleton" rows={2} message="تحميل القائمة" />
        <ErrorState title="تعذّر الجلب" description="خطأ مؤقت" onRetry={onRetry} />
        <EmptyState title="لا توجد بيانات" description="ابدأ بالإضافة" />
        <ConfirmationDialog
          open={false}
          onOpenChange={onOpenChange}
          title="تأكيد الإجراء"
          description="هل أنت متأكد؟"
          tone="destructive"
          isPending={true}
          onConfirm={onConfirm}
        />
      </ToastProvider>,
    );

    // Toast live regions & manual dismiss
    await user.click(screen.getByRole("button", { name: "show-success" }));
    expect(await screen.findByText("تم الحفظ")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "show-error" }));
    expect(await screen.findByText("فشل الاتصال")).toBeInTheDocument();
    const dismissButtons = screen.getAllByRole("button", { name: "إغلاق الإشعار" });
    await user.click(dismissButtons[0]!);
    expect(screen.queryByText("تم الحفظ")).not.toBeInTheDocument();

    // ErrorState retry
    await user.click(screen.getByRole("button", { name: "إعادة المحاولة" }));
    expect(onRetry).toHaveBeenCalledTimes(1);

    // ConfirmationDialog blocks Escape & disables confirm while isPending=true
    rerender(
      <ToastProvider>
        <ConfirmationDialog
          open={true}
          onOpenChange={onOpenChange}
          title="تأكيد الإجراء"
          description="هل أنت متأكد؟"
          tone="destructive"
          isPending={true}
          onConfirm={onConfirm}
        />
      </ToastProvider>,
    );
    const dialog = screen.getByRole("dialog", { name: "تأكيد الإجراء" });
    expect(within(dialog).getByRole("button", { name: "تأكيد" })).toBeDisabled();
    await user.keyboard("{Escape}");
    expect(onOpenChange).not.toHaveBeenCalled();

    rerender(
      <ToastProvider>
        <ConfirmationDialog
          open={true}
          onOpenChange={onOpenChange}
          title="تأكيد الإجراء"
          description="هل أنت متأكد؟"
          tone="destructive"
          isPending={false}
          onConfirm={onConfirm}
        />
      </ToastProvider>,
    );
    await user.click(screen.getByRole("button", { name: "تأكيد" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("supports collapsible desktop sidebar rail persistence, breadcrumbs, and user account menu in AppShell", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    const mockClient = new MockApiClient({ initialUser: ALPHA_SUPERVISOR_USER });
    const router = createMemoryRouter(create_app_routes(), {
      initialEntries: ["/catalog/mappings?view=links"],
    });

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <RouterProvider router={router} />
      </AppProviders>,
    );

    const aside = await screen.findByRole(
      "complementary",
      { name: "القائمة الجانبية" },
      { timeout: 5000 },
    );
    expect(aside).toHaveAttribute("data-collapsed", "false");

    // Header shows concise page breadcrumb without duplicating restaurant name when sidebar is open
    const header = screen.getAllByRole("banner")[0]!;
    const breadcrumbNav = within(header).getByRole("navigation", { name: "مسار الصفحة" });
    expect(within(breadcrumbNav).getByText("القائمة والأسعار")).toBeInTheDocument();
    expect(within(breadcrumbNav).getByText("ربط الأصناف")).toBeInTheDocument();

    // Collapse desktop rail -> persists in localStorage
    const collapseBtn = screen.getByRole("button", { name: "طي القائمة الجانبية" });
    await user.click(collapseBtn);
    expect(aside).toHaveAttribute("data-collapsed", "true");
    expect(window.localStorage.getItem("ordura_sidebar_collapsed")).toBe("true");
    expect(screen.getByRole("button", { name: "توسيع القائمة الجانبية" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );

    // User Account Menu displays full identity, role, tenant, and assigned branches count
    await user.click(screen.getByRole("button", { name: "قائمة حساب المستخدم" }));
    const accountMenu = screen.getByRole("menu");
    expect(within(accountMenu).getByText("سارة مشرفة الفرع")).toBeInTheDocument();
    expect(within(accountMenu).getByText("supervisor@ordura.example")).toBeInTheDocument();
    expect(within(accountMenu).getByText("مشرف فرع")).toBeInTheDocument();
    expect(screen.getByText("مطعم ألفا للبرجر")).toBeInTheDocument();
    expect(within(accountMenu).getByText(/الفروع المسندة: 1/)).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });
});
