import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeAll, expect, it, vi } from "vitest";
import { PasswordRecovery } from "./password_recovery";
import { PasswordResetRequests } from "./password_reset_requests";

const api = vi.hoisted(() => ({
  request_password_reset: vi.fn(),
  list_password_reset_requests: vi.fn(),
  change_password: vi.fn(),
}));
const auth = vi.hoisted(() => ({ user: { id: "a", role: "RESTAURANT_ADMIN" }, logout: vi.fn() }));
vi.mock("@/app/api_client_context", () => ({ use_api_client: () => api }));
vi.mock("./auth_context", () => ({ use_auth: () => auth }));

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new Event("close")); };
});

const cashier = {
  user_id: "c", full_name: "سالم أحمد", email: "salem@od.example", role: "CASHIER",
  restaurant_name: "حازم", requested_at: "2026-12-30T20:00:00Z",
};

function render_requests() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <PasswordResetRequests />
    </QueryClientProvider>,
  );
}

it("sends the typed email and answers without confirming that the account exists", async () => {
  api.request_password_reset.mockResolvedValue(undefined);
  render(<PasswordRecovery initialEmail="salem@od.example" onBack={() => undefined} />);

  fireEvent.click(screen.getByRole("button", { name: "أرسل الطلب" }));

  expect(await screen.findByRole("status")).toHaveTextContent(/إذا كان salem@od.example مسجلاً/);
  expect(api.request_password_reset).toHaveBeenCalledWith("salem@od.example");
});

it("lets the admin answer a request, which then leaves the list", async () => {
  api.list_password_reset_requests.mockResolvedValueOnce([cashier]).mockResolvedValue([]);
  api.change_password.mockResolvedValue(undefined);
  render_requests();

  fireEvent.click(await screen.findByRole("button", { name: "تعيين كلمة جديدة" }));
  const type = (label: RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
  type(/كلمة مرورك الحالية/, "my-own-password");
  type(/^كلمة المرور الجديدة/, "a-brand-new-one");
  type(/تأكيد/, "a-brand-new-one");
  fireEvent.submit(screen.getByRole("button", { name: "حفظ كلمة المرور" }).closest("form")!);

  expect(await screen.findByText(/تغيّرت كلمة مرور سالم أحمد/)).toBeInTheDocument();
  expect(api.change_password).toHaveBeenCalledWith({
    current_password: "my-own-password", new_password: "a-brand-new-one", target_email: "salem@od.example",
  });
  await waitFor(() => expect(screen.queryByText("طلبات استعادة كلمة المرور")).not.toBeInTheDocument());
});

it("does not ask for requests on behalf of a cashier", () => {
  api.list_password_reset_requests.mockClear();
  auth.user.role = "CASHIER";
  render_requests();
  expect(api.list_password_reset_requests).not.toHaveBeenCalled();
});
