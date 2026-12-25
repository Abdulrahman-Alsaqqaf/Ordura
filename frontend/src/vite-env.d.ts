/// <reference types="vite/client" />

declare const __ORDURA_ENABLE_MOCK__: boolean;

interface ImportMetaEnv {
  readonly VITE_DATA_MODE?: string;
  readonly VITE_ALLOW_DEMO_BUILD?: string;
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_APP_TITLE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
