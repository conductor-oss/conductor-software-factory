/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** The API's base URL (api/openapi.yaml), e.g. https://api.example.com; unset, the page's own origin. */
  readonly VITE_API_BASE_URL?: string;
}
