import { describe, expect, it } from "vitest";
import { sync_error_ar } from "@/features/catalog/sync_error_text";

describe("sync_error_ar", () => {
  it("explains known technical reasons in Arabic", () => {
    expect(sync_error_ar("Partner outbound endpoint URL not configured")).toBe("التطبيق لم يفعّل استقبال التحديثات لمطعمك بعد");
    expect(sync_error_ar("HTTP 503")).toBe("حدث عطل في التطبيق");
    expect(sync_error_ar("Request timed out")).toBe("لم يرد التطبيق في الوقت المحدد");
  });

  it("never shows an unknown English message, and keeps Arabic ones", () => {
    expect(sync_error_ar("weird failure xyz")).toBe("لم يقبل التطبيق التحديث");
    expect(sync_error_ar("السعر أقل من المسموح")).toBe("السعر أقل من المسموح");
  });
});
