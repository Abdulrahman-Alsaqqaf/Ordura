import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { AppProviders } from "@/app/app_providers";
import { LoginPage } from "./login_page";

describe("LoginPage", () => {
  it("shows the platform's own mark and names no delivery company", async () => {
    const { container } = render(
      <AppProviders env={{ dataMode: "live", apiBaseUrl: "", appTitle: "ORDURA" }}>
        <MemoryRouter>
          <LoginPage />
        </MemoryRouter>
      </AppProviders>,
    );

    expect(await screen.findByRole("img", { name: "ORDURA" })).toBeInTheDocument();
    expect(container).not.toHaveTextContent(/وصّلي|لقمة/);
  });
});
