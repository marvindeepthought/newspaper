/// <reference types="vite/client" />
/// <reference types="vite-plugin-pwa/client" />

/** `<package.json version>+<commit>`, injected by vite.config.ts. */
declare const __APP_VERSION__: string;

/** Test-only switches set by Playwright's addInitScript (app/tests/README.md). Inert when absent. */
interface Window {
  __NEWSPAPER_TEST__?: { throwOnRender?: boolean };
}
