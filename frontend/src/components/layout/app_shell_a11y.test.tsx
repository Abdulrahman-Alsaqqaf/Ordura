import { readFileSync } from "node:fs";
import path from "node:path";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { CurrentUserResponse, TrustedStoreDTO } from "@/api/api_types";
import { AppProviders } from "@/app/app_providers";
import { create_app_routes } from "@/app/router";
import { PartnerMappingFormDialog } from "@/features/catalog/partner_mapping_form_dialog";
import { create_query_client } from "@/lib/query_client";
import { MockApiClient } from "@/mocks/mock_api_client";
import { MOCK_IDS } from "@/mocks/seed_fixtures";

const ALPHA_ADMIN_USER: CurrentUserResponse = {
  id: MOCK_IDS.userAlphaAdmin,
  tenant_id: MOCK_IDS.tenantAlpha,
  tenant_name: "مطعم ألفا للبرجر",
  email: "dev.admin@ordura.example",
  full_name: "أحمد مدير مطعم ألفا",
  role: "RESTAURANT_ADMIN",
  is_active: true,
  assigned_branch_ids: [],
};

const SAMPLE_ELIGIBLE_STORE: TrustedStoreDTO = {
  id: "66666666-6666-4666-8666-666666666601",
  integration_id: MOCK_IDS.integrationAlphaA,
  source_id: MOCK_IDS.partnerA,
  source_code: "mock_partner_a",
  source_name: "Mock Partner A",
  branch_id: MOCK_IDS.branchAlpha01,
  branch_code: "ALP-RYD-01",
  branch_name: "فرع العليا — الرياض",
  external_store_id: "STORE-ALP-A-01",
  is_active: true,
  branch_is_active: true,
  integration_is_active: true,
};

function parse_css_block_vars(cssText: string, selectorRegex: RegExp): Record<string, string> {
  const match = selectorRegex.exec(cssText);
  if (!match || !match[1]) {
    return {};
  }
  const vars: Record<string, string> = {};
  for (const m of match[1].matchAll(/(--[a-zA-Z0-9-]+)\s*:\s*([^;]+);/g)) {
    vars[m[1]!] = m[2]!.trim();
  }
  return vars;
}

function resolve_css_var(tokenName: string, vars: Record<string, string>, depth = 0): string {
  if (depth > 10) {
    return "";
  }
  const raw = vars[tokenName]?.trim() ?? "";
  const ref = /^var\((--[a-zA-Z0-9-]+)\)$/.exec(raw);
  if (ref && ref[1]) {
    return resolve_css_var(ref[1], vars, depth + 1);
  }
  return raw;
}

function compute_wcag_contrast(hexA: string, hexB: string): number {
  const toLinear = (channel255: number) => {
    const srgb = channel255 / 255;
    return srgb <= 0.03928 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4;
  };
  const relLum = (hex: string) => {
    const clean = hex.replace(/^#/, "");
    const r = Number.parseInt(clean.slice(0, 2), 16);
    const g = Number.parseInt(clean.slice(2, 4), 16);
    const b = Number.parseInt(clean.slice(4, 6), 16);
    return 0.2126 * toLinear(r) + 0.7152 * toLinear(g) + 0.0722 * toLinear(b);
  };
  const l1 = relLum(hexA);
  const l2 = relLum(hexB);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

describe("F4.6 / R4 — Accessibility & Contrast Remediation", () => {
  it("enforces Radix Focus Trap, background isolation, Escape dismissal, and focus restoration on AppShell mobile drawer (F4.5-B6-MIN-1)", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });

    const router = createMemoryRouter(create_app_routes(), {
      initialEntries: ["/orders"],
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

    const openDrawerBtn = await screen.findByRole(
      "button",
      { name: /فتح القائمة الجانبية/i },
      { timeout: 5000 },
    );

    await user.click(openDrawerBtn);

    const drawer = await screen.findByRole("dialog", { name: /القائمة الجانبية للجوال/i });
    expect(drawer).toHaveAttribute("aria-modal", "true");
    expect(drawer).toHaveAttribute("dir", "rtl");
    expect(document.body.style.overflow).toBe("hidden");

    // Background page controls (e.g. account menu trigger) must be hidden from assistive tech while drawer is open
    expect(screen.queryByRole("button", { name: /قائمة حساب المستخدم/i })).not.toBeInTheDocument();

    // Initial focus starts on the close button inside the drawer
    const closeBtn = within(drawer).getByRole("button", { name: /إغلاق القائمة الجانبية/i });
    expect(closeBtn).toHaveFocus();

    // Tabbing forward past every link inside the drawer MUST stay trapped inside the drawer (cycle back)
    const drawerLinks = within(drawer).getAllByRole("link");
    expect(drawerLinks.length).toBeGreaterThanOrEqual(5);
    for (let step = 0; step < drawerLinks.length + 3; step += 1) {
      await user.tab();
      expect(drawer.contains(document.activeElement)).toBe(true);
    }

    // Shift+Tab from the first focusable control wraps back inside the drawer rather than escaping
    closeBtn.focus();
    await user.tab({ shift: true });
    expect(drawer.contains(document.activeElement)).toBe(true);

    // Escape closes the drawer, restores focus to opener, unlocks scroll, and exposes background again
    await user.keyboard("{Escape}");
    expect(
      screen.queryByRole("dialog", { name: /القائمة الجانبية للجوال/i }),
    ).not.toBeInTheDocument();
    expect(openDrawerBtn).toHaveFocus();
    expect(document.body.style.overflow).toBe("");
    expect(screen.getByRole("button", { name: /قائمة حساب المستخدم/i })).toBeInTheDocument();
  });

  it("supports WAI-ARIA roving tabindex and Arrow/Home/End keyboard navigation in PartnerMappingFormDialog radio group (F4.5-B6-MIN-3)", async () => {
    const user = userEvent.setup();
    const queryClient = create_query_client();
    const mockClient = new MockApiClient({ initialUser: ALPHA_ADMIN_USER });

    render(
      <AppProviders
        env={{ dataMode: "mock", apiBaseUrl: "", appTitle: "ORDURA" }}
        queryClient={queryClient}
        apiClient={mockClient}
      >
        <PartnerMappingFormDialog
          open={true}
          mode="create"
          stores={[SAMPLE_ELIGIBLE_STORE]}
          onOpenChange={vi.fn()}
          onSuccess={vi.fn()}
        />
      </AppProviders>,
    );

    const radioGroup = await screen.findByRole("radiogroup", { name: /اختيار طريقة المطابقة/i });
    const extIdRadio = within(radioGroup).getByRole("radio", { name: /معرّف خارجي/i });
    const normNameRadio = within(radioGroup).getByRole("radio", { name: /اسم مطبّع/i });

    // Initial state: EXTERNAL_ID checked with tabIndex=0; NORMALIZED_NAME unchecked with tabIndex=-1
    expect(extIdRadio).toHaveAttribute("aria-checked", "true");
    expect(extIdRadio).toHaveAttribute("tabindex", "0");
    expect(normNameRadio).toHaveAttribute("aria-checked", "false");
    expect(normNameRadio).toHaveAttribute("tabindex", "-1");

    // Focus EXTERNAL_ID and navigate with ArrowLeft (RTL forward) -> NORMALIZED_NAME
    extIdRadio.focus();
    await user.keyboard("{ArrowLeft}");
    expect(normNameRadio).toHaveAttribute("aria-checked", "true");
    expect(normNameRadio).toHaveAttribute("tabindex", "0");
    expect(normNameRadio).toHaveFocus();
    expect(extIdRadio).toHaveAttribute("aria-checked", "false");
    expect(extIdRadio).toHaveAttribute("tabindex", "-1");
    expect(screen.getByLabelText(/اسم الصنف الخام لدى الشريك/i)).toBeInTheDocument();

    // ArrowRight -> back to EXTERNAL_ID
    await user.keyboard("{ArrowRight}");
    expect(extIdRadio).toHaveAttribute("aria-checked", "true");
    expect(extIdRadio).toHaveAttribute("tabindex", "0");
    expect(extIdRadio).toHaveFocus();
    expect(screen.getByLabelText(/معرّف الصنف الخارجي لدى الشريك/i)).toBeInTheDocument();

    // ArrowDown -> NORMALIZED_NAME
    await user.keyboard("{ArrowDown}");
    expect(normNameRadio).toHaveAttribute("aria-checked", "true");
    expect(normNameRadio).toHaveFocus();

    // ArrowUp -> EXTERNAL_ID
    await user.keyboard("{ArrowUp}");
    expect(extIdRadio).toHaveAttribute("aria-checked", "true");
    expect(extIdRadio).toHaveFocus();

    // End -> last option (NORMALIZED_NAME)
    await user.keyboard("{End}");
    expect(normNameRadio).toHaveAttribute("aria-checked", "true");
    expect(normNameRadio).toHaveAttribute("tabindex", "0");
    expect(normNameRadio).toHaveFocus();

    // Home -> first option (EXTERNAL_ID)
    await user.keyboard("{Home}");
    expect(extIdRadio).toHaveAttribute("aria-checked", "true");
    expect(extIdRadio).toHaveAttribute("tabindex", "0");
    expect(extIdRadio).toHaveFocus();

    // Verify radio card description uses high-contrast secondary text token (>= 4.5:1 on bg-brand-subtle)
    const extDescription = within(extIdRadio).getByText(/مطابقة بالمعرّف الدقيق/i);
    const normDescription = within(normNameRadio).getByText(/يُرسَل اسم الصنف الخام/i);
    expect(extDescription.className).toContain("var(--color-text-secondary)");
    expect(normDescription.className).toContain("var(--color-text-secondary)");
  });

  it("verifies WCAG 2.1 AA text (>= 4.5:1) and non-text control border (>= 3.0:1) contrast ratios directly from tokens.css (F4.5-B6-MIN-2)", () => {
    const tokensPath = path.resolve(process.cwd(), "src/styles/tokens.css");
    const cssText = readFileSync(tokensPath, "utf-8");

    const lightVars = parse_css_block_vars(cssText, /:root\s*\{([\s\S]*?)\n\}/);
    const darkOverrides = parse_css_block_vars(
      cssText,
      /\[data-theme="dark"\]\s*\{([\s\S]*?)\n\}/,
    );
    const darkVars = { ...lightVars, ...darkOverrides };

    const bgSurface = resolve_css_var("--color-bg-surface", lightVars);
    const bgCanvas = resolve_css_var("--color-bg-canvas", lightVars);
    const bgSubtle = resolve_css_var("--color-bg-subtle", lightVars);
    const bgBrandSubtle = resolve_css_var("--color-bg-brand-subtle", lightVars);

    const textPrimary = resolve_css_var("--color-text-primary", lightVars);
    const textSecondary = resolve_css_var("--color-text-secondary", lightVars);
    const textMuted = resolve_css_var("--color-text-muted", lightVars);
    const inputBorder = resolve_css_var("--comp-input-border", lightVars);
    const controlBorder = resolve_css_var("--color-border-control", lightVars);
    const inputBg = resolve_css_var("--comp-input-bg", lightVars);

    // Official ORDURA Modern Brand System literal anchor tokens
    expect(lightVars["--ordura-primary-900"]).toBe("#0b2e3b");
    expect(lightVars["--ordura-primary-700"]).toBe("#0b6670");
    expect(lightVars["--ordura-primary-500"]).toBe("#14b8a6");
    expect(lightVars["--ordura-accent-500"]).toBe("#f97316");
    expect(lightVars["--ordura-bg"]).toBe("#f4f7f9");
    expect(lightVars["--ordura-surface"]).toBe("#ffffff");
    expect(lightVars["--ordura-border"]).toBe("#e5e7eb");
    expect(lightVars["--ordura-text-secondary"]).toBe("#64748b");

    // Approved ORDURA Original Brand control border token (#64748B; WCAG SC 1.4.11 >= 3.0:1 across Light surfaces)
    expect(resolve_css_var("--primitive-neutral-450", lightVars)).toBe("#64748b");
    expect(controlBorder).toBe("#64748b");
    expect(inputBorder).toBe("#64748b");

    // Verify core ORDURA original palette anchor tokens resolve cleanly through primitives
    expect(resolve_css_var("--primitive-navy-800", lightVars)).toBe("#0b2e3b");
    expect(resolve_css_var("--primitive-teal-600", lightVars)).toBe("#0b6670");
    expect(resolve_css_var("--primitive-teal-500", lightVars)).toBe("#14b8a6");
    expect(resolve_css_var("--primitive-orange-500", lightVars)).toBe("#f97316");
    expect(bgCanvas).toBe("#f4f7f9");
    expect(bgSurface).toBe("#ffffff");
    expect(resolve_css_var("--color-border-default", lightVars)).toBe("#e5e7eb");

    // Normal text WCAG 2.1 AA >= 4.5:1 across all used backgrounds
    expect(compute_wcag_contrast(textPrimary, bgSurface)).toBeGreaterThanOrEqual(7.0);
    expect(compute_wcag_contrast(textSecondary, bgSurface)).toBeGreaterThanOrEqual(4.5);
    expect(compute_wcag_contrast(textSecondary, bgCanvas)).toBeGreaterThanOrEqual(4.5);
    expect(compute_wcag_contrast(textSecondary, bgSubtle)).toBeGreaterThanOrEqual(4.5);
    expect(compute_wcag_contrast(textSecondary, bgBrandSubtle)).toBeGreaterThanOrEqual(4.5);
    expect(compute_wcag_contrast(textMuted, bgSurface)).toBeGreaterThanOrEqual(4.5);
    expect(compute_wcag_contrast(textMuted, bgCanvas)).toBeGreaterThanOrEqual(4.5);

    // Product accent buttons (Restaurant Primary Teal, Cashier Orange CTA, Admin Navy)
    expect(
      compute_wcag_contrast("#ffffff", resolve_css_var("--primitive-teal-600", lightVars)),
    ).toBeGreaterThanOrEqual(4.5);
    expect(
      compute_wcag_contrast("#ffffff", resolve_css_var("--primitive-orange-600", lightVars)),
    ).toBeGreaterThanOrEqual(4.5);
    expect(
      compute_wcag_contrast("#ffffff", resolve_css_var("--primitive-navy-800", lightVars)),
    ).toBeGreaterThanOrEqual(4.5);

    // Non-text UI control borders WCAG 2.1 SC 1.4.11 >= 3.0:1 across actual input & surrounding surfaces
    expect(compute_wcag_contrast(inputBorder, inputBg)).toBeGreaterThanOrEqual(3.0);
    expect(compute_wcag_contrast(controlBorder, bgCanvas)).toBeGreaterThanOrEqual(3.0);
    expect(compute_wcag_contrast(controlBorder, bgSubtle)).toBeGreaterThanOrEqual(3.0);

    // Dark-theme scaffold control border parity check
    const darkControlBorder = resolve_css_var("--color-border-control", darkVars);
    const darkSurface = resolve_css_var("--color-bg-surface", darkVars);
    expect(compute_wcag_contrast(darkControlBorder, darkSurface)).toBeGreaterThanOrEqual(3.0);
  });
});
