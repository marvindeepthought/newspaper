# App

The PWA: Preact, Vite, TypeScript, `vite-plugin-pwa` (Workbox, shell only) and `idb` (TDD §1, §8). It reads one edition file a day and keeps the edition, saves and events in IndexedDB on the phone.

- Commands: `npm ci`, `npm run lint`, `npm run typecheck` (also fails if `src/edition.ts` drifts from `pipeline/schemas/edition.schema.json`), `npm test`, `npm run e2e`. `npm run gen:types` regenerates the edition types.
- The test contract (events, stores, fixtures, clock, test ids, strings, helpers) is [tests/README.md](tests/README.md).
- `public/_headers` sets `no-cache` on `/editions/*` and a self-only CSP. No third-party scripts, fonts or analytics. Styles go in CSS files, never inline `style` attributes in HTML (the CSP has no `unsafe-inline`).

## Event timing (A7) 🆕

How A7 reads PRD 8.1 where the event table names an action but not its moment. The test contract in [tests/README.md](tests/README.md) still holds; this only adds to it.

- `screen_view` {screen, seconds} is logged when a screen stops being in view: on leaving it for another screen (Stats or Saved from the deck, Back from Stats or Saved), or when the app goes to the background while it is in view, before that `app_background`. `seconds` is the whole seconds it was in view since it came into view or since the last return to the app. `deck` is the deck screen whatever it shows (a card, the end card or an edition state).
- `card_advance` `dwell_ms` counts only the time the card was in view: time on Saved or Stats and time in the background are left out.
- `client_error` {where, message} is also logged for an uncaught error (`where` `window`) and an unhandled promise rejection (`where` `promise`), at most 10 per open of the app.
- Stepping back from the end card logs no `card_back` (it has no story; docs/known-limits.md).

## Preview links (O4, O1b) 🆕

A same-repo PR into `main` that changes `app/` gets a preview deploy from `.github/workflows/preview.yml`: the PR's app is built with no secrets, then main's `pipeline/` deploys it with a synthetic sample edition to the `pr-<n>` branch of the Pages project named by the `PAGES_PROJECT` repo variable. The link is posted as one PR comment, edited in place on each push. Sample stories start `Sample:` and link to `example.com`; real editions are only ever deployed to production by `deploy-app.yml` and the daily run.
