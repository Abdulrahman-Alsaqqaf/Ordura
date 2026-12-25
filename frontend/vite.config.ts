import { fileURLToPath, URL } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const proxyTarget = env.ORDURA_DEV_PROXY_TARGET?.trim() || "http://127.0.0.1:8000";
  const rawDataMode = (process.env.VITE_DATA_MODE ?? env.VITE_DATA_MODE)?.trim().toLowerCase();
  const allowDemoBuild =
    (process.env.VITE_ALLOW_DEMO_BUILD ?? env.VITE_ALLOW_DEMO_BUILD)?.trim().toLowerCase() ===
    "true";

  let resolvedDataMode: "mock" | "live";
  if (mode === "test") {
    resolvedDataMode = rawDataMode === "live" ? "live" : "mock";
  } else if (command === "build") {
    // Production builds fail closed when VITE_DATA_MODE is omitted, invalid, or accidentally mock.
    if (!rawDataMode) {
      throw new Error(
        'VITE_DATA_MODE is required for production builds. Set VITE_DATA_MODE=live for production, or set both VITE_DATA_MODE=mock and VITE_ALLOW_DEMO_BUILD=true strictly for isolated Demo builds.',
      );
    }
    if (rawDataMode !== "live" && rawDataMode !== "mock") {
      throw new Error(
        `Invalid VITE_DATA_MODE "${rawDataMode}". Allowed values are strictly "live" or "mock".`,
      );
    }
    if (rawDataMode === "mock" && !allowDemoBuild) {
      throw new Error(
        'Refusing to emit a Mock production build without explicit opt-in. Set VITE_ALLOW_DEMO_BUILD=true strictly for isolated Demo builds, or set VITE_DATA_MODE=live for production.',
      );
    }
    resolvedDataMode = rawDataMode;
  } else {
    // Local dev server allows explicit live/mock and defaults to explicit local mock only in dev.
    if (rawDataMode && rawDataMode !== "live" && rawDataMode !== "mock") {
      throw new Error(
        `Invalid VITE_DATA_MODE "${rawDataMode}". Allowed values are strictly "live" or "mock".`,
      );
    }
    resolvedDataMode = rawDataMode === "live" ? "live" : "mock";
  }

  // Strip all mock code, fixtures, quick-login UI, and dev labels completely from Live bundles.
  const enableMockBundle = mode === "test" || resolvedDataMode === "mock";

  return {
    plugins: [react(), tailwindcss()],
    define: {
      __ORDURA_ENABLE_MOCK__: JSON.stringify(enableMockBundle),
    },
    resolve: {
      alias: {
        "@": fileURLToPath(new URL("./src", import.meta.url)),
      },
    },
    server: {
      host: "localhost",
      port: 5173,
      strictPort: true,
      proxy: {
        "/api": {
          target: proxyTarget,
          // Updates only the proxied Host header; keeps browser HTTP `Origin` intact
          // for Backend CORS_ORIGINS validation. `rewriteWsOrigin` is intentionally unused.
          changeOrigin: true,
        },
        "/health": {
          target: proxyTarget,
          changeOrigin: true,
        },
      },
    },
    preview: {
      host: "localhost",
      port: 4173,
      strictPort: true,
    },
    build: {
      outDir: "dist",
      sourcemap: false,
      target: "es2022",
    },
  };
});
