/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE_URL: string;
  readonly VITE_ENABLE_RESEARCH_FEATURES?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
