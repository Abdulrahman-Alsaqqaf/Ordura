import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { AppProviders } from "@/app/app_providers";
import { LoginPage } from "./login_page";

function render_login() {
  return render(
    <AppProviders env={{ dataMode: "live", apiBaseUrl: "", appTitle: "ORDURA" }}>
      <MemoryRouter>
        <LoginPage />
      </MemoryRouter>
    </AppProviders>,
  );
}

describe("LoginPage", () => {
  it("shows the platform's own mark and names no delivery company", async () => {
    const { container } = render_login();

    expect(await screen.findByRole("img", { name: "ORDURA" })).toBeInTheDocument();
    expect(container).not.toHaveTextContent(/وصّلي|لقمة/);
  });

  it("warns about Caps Lock only while it is on", async () => {
    render_login();
    const password = await screen.findByLabelText("كلمة المرور");

    fireEvent.keyUp(password, { key: "A", modifierCapsLock: true });
    expect(screen.getByText(/Caps Lock/)).toBeInTheDocument();

    fireEvent.keyUp(password, { key: "CapsLock", modifierCapsLock: false });
    expect(screen.queryByText(/Caps Lock/)).not.toBeInTheDocument();
  });

  it("opens password recovery with the typed email, and returns", async () => {
    render_login();
    fireEvent.change(await screen.findByLabelText("البريد الإلكتروني"), { target: { value: "salem@od.example" } });

    fireEvent.click(screen.getByRole("button", { name: "نسيت كلمة المرور؟" }));
    expect(screen.getByRole("heading", { name: "استعادة كلمة المرور" })).toBeInTheDocument();
    expect(screen.getByLabelText("البريد الإلكتروني")).toHaveValue("salem@od.example");

    fireEvent.click(screen.getByRole("button", { name: "العودة إلى تسجيل الدخول" }));
    expect(screen.getByRole("heading", { name: "تسجيل الدخول" })).toBeInTheDocument();
  });
});
