# App

The PWA: Preact, Vite, TypeScript, `vite-plugin-pwa` (Workbox, shell only) and `idb` (TDD §1, §8). It reads one edition file a day and keeps the edition, saves and events in IndexedDB on the phone.

- Commands: `npm ci`, `npm run lint`, `npm run typecheck` (also fails if `src/edition.ts` drifts from `pipeline/schemas/edition.schema.json`), `npm test`, `npm run e2e`. `npm run gen:types` regenerates the edition types.
- The test contract (events, stores, fixtures, clock, test ids, strings, helpers) is [tests/README.md](tests/README.md).
- `public/_headers` sets `no-cache` on `/editions/*` and a self-only CSP. No third-party scripts, fonts or analytics. Styles go in CSS files, never inline `style` attributes in HTML (the CSP has no `unsafe-inline`).
