import { describe, expect, it } from "vitest";
import {
  parse_api_base_url,
  parse_data_mode,
  read_runtime_env_config,
} from "@/lib/env_config";

describe("env_config", () => {
  it("fails closed in production when VITE_DATA_MODE is missing, while defaulting dev/test to mock", () => {
    expect(() => read_runtime_env_config({}, { isProduction: true })).toThrow(
      /Missing VITE_DATA_MODE/i,
    );
    expect(() => parse_data_mode(undefined, { isProduction: true })).toThrow(/fail-closed/i);
    expect(() => parse_data_mode("   ", { isProduction: true })).toThrow(/fail-closed/i);

    const devConfig = read_runtime_env_config({}, { isProduction: false });
    expect(devConfig).toEqual({
      dataMode: "mock",
      apiBaseUrl: "",
      appTitle: "ORDURA",
    });

    const prodLiveConfig = read_runtime_env_config(
      { VITE_DATA_MODE: "live", VITE_API_BASE_URL: "https://api.ordura.ye" },
      { isProduction: true },
    );
    expect(prodLiveConfig).toEqual({
      dataMode: "live",
      apiBaseUrl: "https://api.ordura.ye",
      appTitle: "ORDURA",
    });
  });

  it("refuses mock mode in production builds unless VITE_ALLOW_DEMO_BUILD=true is explicitly set (m-8)", () => {
    expect(() =>
      read_runtime_env_config({ VITE_DATA_MODE: "mock" }, { isProduction: true }),
    ).toThrow(/VITE_ALLOW_DEMO_BUILD/i);
    expect(() => parse_data_mode("mock", { isProduction: true })).toThrow(/VITE_ALLOW_DEMO_BUILD/i);

    const demoProd = read_runtime_env_config(
      { VITE_DATA_MODE: "mock", VITE_ALLOW_DEMO_BUILD: "true" },
      { isProduction: true },
    );
    expect(demoProd.dataMode).toBe("mock");
  });

  it("accepts mock and live modes case-insensitively", () => {
    expect(parse_data_mode("MOCK")).toBe("mock");
    expect(parse_data_mode(" live ")).toBe("live");
  });

  it("fails closed on unrecognized VITE_DATA_MODE values", () => {
    expect(() => parse_data_mode("production")).toThrow(/Invalid VITE_DATA_MODE/i);
    expect(() => parse_data_mode("staging")).toThrow(/fail-closed/i);
  });

  it("normalizes valid origin-only http(s) base URLs by removing trailing slashes", () => {
    expect(parse_api_base_url("https://api.ordura.example///", { isProduction: true })).toBe(
      "https://api.ordura.example",
    );
    expect(parse_api_base_url("http://127.0.0.1:8000/", { isProduction: false })).toBe(
      "http://127.0.0.1:8000",
    );
    expect(parse_api_base_url("http://localhost:8000", { isProduction: true })).toBe(
      "http://localhost:8000",
    );
  });

  it("rejects subpaths, insecure production http://, and malformed VITE_API_BASE_URL values (M-5)", () => {
    expect(() => parse_api_base_url("https://api.ordura.example/v1")).toThrow(/subpath/i);
    expect(() => parse_api_base_url("https://api.ordura.example/api/v1")).toThrow(/subpath/i);
    expect(() =>
      parse_api_base_url("http://api.ordura.example", { isProduction: true }),
    ).toThrow(/Insecure http:\/\//i);
    expect(() =>
      read_runtime_env_config(
        { VITE_DATA_MODE: "live", VITE_API_BASE_URL: "http://api.ordura.example" },
        { isProduction: true },
      ),
    ).toThrow(/Insecure http:\/\//i);
    expect(() => parse_api_base_url("javascript:alert(1)")).toThrow(/Unsupported protocol/i);
    expect(() => parse_api_base_url("not-a-url")).toThrow(/Invalid VITE_API_BASE_URL/i);
    expect(() => parse_api_base_url("https://user:pass@api.ordura.example")).toThrow(
      /embedded credentials/i,
    );
    expect(() => parse_api_base_url("https://api.ordura.example?foo=bar")).toThrow(
      /query parameters/i,
    );
  });
});
