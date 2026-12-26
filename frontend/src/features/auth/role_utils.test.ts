import { describe, expect, it } from "vitest";
import {
  can_write_catalog,
  get_default_route_for_role,
  get_identity_scope_key,
  get_role_label_ar,
  is_official_role,
  is_platform_super_admin,
  is_restaurant_role,
  resolve_post_login_redirect,
} from "@/features/auth/role_utils";

describe("role_utils (RBAC v2.3.0 strict contract)", () => {
  it("recognizes strictly the 4 official roles including CASHIER and rejects unknown roles fail-closed", () => {
    expect(is_official_role("RESTAURANT_ADMIN")).toBe(true);
    expect(is_official_role("BRANCH_SUPERVISOR")).toBe(true);
    expect(is_official_role("CASHIER")).toBe(true);
    expect(is_official_role("PLATFORM_SUPER_ADMIN")).toBe(true);

    expect(is_official_role("DELIVERY_CASHIER")).toBe(false);
    expect(is_official_role("STAFF")).toBe(false);
    expect(is_official_role("")).toBe(false);
    expect(is_official_role(null)).toBe(false);
  });

  it("enforces restaurant vs platform role predicates and catalog write permission", () => {
    expect(is_restaurant_role("RESTAURANT_ADMIN")).toBe(true);
    expect(is_restaurant_role("BRANCH_SUPERVISOR")).toBe(true);
    expect(is_restaurant_role("CASHIER")).toBe(true);
    expect(is_restaurant_role("PLATFORM_SUPER_ADMIN")).toBe(false);

    expect(is_platform_super_admin("PLATFORM_SUPER_ADMIN")).toBe(true);
    expect(is_platform_super_admin("RESTAURANT_ADMIN")).toBe(false);

    expect(can_write_catalog("RESTAURANT_ADMIN")).toBe(true);
    expect(can_write_catalog("BRANCH_SUPERVISOR")).toBe(false);
    expect(can_write_catalog("CASHIER")).toBe(false);
    expect(can_write_catalog("PLATFORM_SUPER_ADMIN")).toBe(false);
  });

  it("maps default routes and Arabic labels accurately per role", () => {
    expect(get_default_route_for_role("RESTAURANT_ADMIN")).toBe("/dashboard");
    expect(get_default_route_for_role("BRANCH_SUPERVISOR")).toBe("/dashboard");
    expect(get_default_route_for_role("CASHIER")).toBe("/cashier");
    expect(get_default_route_for_role("PLATFORM_SUPER_ADMIN")).toBe("/platform-unavailable");
    expect(get_default_route_for_role("DELIVERY_CASHIER")).toBe("/forbidden");

    expect(get_role_label_ar("RESTAURANT_ADMIN")).toBe("مدير المطعم");
    expect(get_role_label_ar("BRANCH_SUPERVISOR")).toBe("مشرف فرع");
    expect(get_role_label_ar("CASHIER")).toBe("كاشير");
    expect(get_role_label_ar("PLATFORM_SUPER_ADMIN")).toBe("مدير المنصة");
  });

  it("resolves post-login redirects safely without open-redirect or cross-role leakage (MAJ-1)", () => {
    expect(resolve_post_login_redirect("PLATFORM_SUPER_ADMIN", "/orders")).toBe(
      "/platform-unavailable",
    );
    expect(resolve_post_login_redirect("DELIVERY_CASHIER", "/orders")).toBe("/forbidden");

    expect(resolve_post_login_redirect("RESTAURANT_ADMIN", "/catalog/items?page=2")).toBe(
      "/catalog/items?page=2",
    );
    expect(resolve_post_login_redirect("RESTAURANT_ADMIN", "/platform-unavailable")).toBe(
      "/dashboard",
    );
    expect(resolve_post_login_redirect("RESTAURANT_ADMIN", "/PLATFORM-UNAVAILABLE/")).toBe(
      "/dashboard",
    );
    expect(resolve_post_login_redirect("RESTAURANT_ADMIN", "/login")).toBe("/dashboard");
    expect(resolve_post_login_redirect("CASHIER", "/login")).toBe("/cashier");
    expect(resolve_post_login_redirect("CASHIER", undefined)).toBe("/cashier");
    expect(resolve_post_login_redirect("RESTAURANT_ADMIN", "/LOGIN/")).toBe("/dashboard");
    expect(resolve_post_login_redirect("RESTAURANT_ADMIN", "/Forbidden?reason=1")).toBe("/dashboard");
    expect(resolve_post_login_redirect("RESTAURANT_ADMIN", "//evil.example/phish")).toBe(
      "/dashboard",
    );
    expect(resolve_post_login_redirect("RESTAURANT_ADMIN", "/..//evil.example")).toBe("/dashboard");
    expect(resolve_post_login_redirect("RESTAURANT_ADMIN", "/.//evil.example")).toBe("/dashboard");
    expect(resolve_post_login_redirect("RESTAURANT_ADMIN", "/a/..//evil.example")).toBe("/dashboard");
    expect(resolve_post_login_redirect("RESTAURANT_ADMIN", "https://evil.example")).toBe("/dashboard");
  });

  it("derives deterministic identity scope keys distinguishing user, tenant_id, role, and anonymous states (F4.6 / R3)", () => {
    expect(get_identity_scope_key(null)).toBe("anonymous");
    expect(get_identity_scope_key(undefined)).toBe("anonymous");

    const alphaAdminA = {
      id: "user-1",
      tenant_id: "tenant-alpha",
      role: "RESTAURANT_ADMIN",
    };
    const alphaAdminCopy = {
      id: "user-1",
      tenant_id: "tenant-alpha",
      role: "RESTAURANT_ADMIN",
    };
    const sameUserBetaTenant = {
      id: "user-1",
      tenant_id: "tenant-beta",
      role: "RESTAURANT_ADMIN",
    };
    const sameUserSupervisor = {
      id: "user-1",
      tenant_id: "tenant-alpha",
      role: "BRANCH_SUPERVISOR",
    };
    const platformAdmin = {
      id: "user-platform",
      tenant_id: null,
      role: "PLATFORM_SUPER_ADMIN",
    };

    expect(get_identity_scope_key(alphaAdminA)).toBe("user-1::tenant-alpha::RESTAURANT_ADMIN");
    expect(get_identity_scope_key(alphaAdminCopy)).toBe(get_identity_scope_key(alphaAdminA));
    expect(get_identity_scope_key(sameUserBetaTenant)).not.toBe(
      get_identity_scope_key(alphaAdminA),
    );
    expect(get_identity_scope_key(sameUserSupervisor)).not.toBe(
      get_identity_scope_key(alphaAdminA),
    );
    expect(get_identity_scope_key(platformAdmin)).toBe(
      "user-platform::no-tenant::PLATFORM_SUPER_ADMIN",
    );
  });
});
