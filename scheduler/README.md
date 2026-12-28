# scheduler: the 5:07 cron Worker (O6)

GitHub's own schedule started `daily.yml` 3 to 15 hours late every day from 14 to 19 Dec. This folder holds a small Cloudflare Worker, on Kirushanth's Cloudflare account, that starts `daily.yml` on time at 05:07 and 06:07 IST. (Kirushanth's card, 19 Dec 11:56Z, "Cloudflare Worker cron (free)": "A tiny Worker on your Cloudflare account calls daily.yml at 5:07 and 6:07 IST. New GitHub token (Actions only, this repo) as a Worker secret. Agents write it; you deploy, step by step.")

This README is the interface contract for O6. Tests: `scheduler/*.test.mjs`, run with `node --test 'scheduler/*.test.mjs'` (Node's built-in runner, no npm packages; Node 22 does not accept a bare directory as a `--test` argument).

## Files

| File | What it is |
| --- | --- |
| `worker.js` | The Worker, an ES module |
| `wrangler.toml` | Worker name, entry point and the 🆕 three cron triggers |
| `*.test.mjs` | Tests (`node:test`); `fetch` is stubbed, no network |

## `worker.js`

Exports:

- `dispatchRequest(env)`: pure, no I/O. Returns `{ url, init }` for one `fetch(url, init)` call:
  - `url`: `https://api.github.com/repos/marvindeepthought/newspaper/actions/workflows/daily.yml/dispatches`
  - `init.method`: `POST`
  - `init.headers` (a plain object or a `Headers`):
    - `Authorization: Bearer <env.GH_TOKEN>`
    - `Accept: application/vnd.github+json`
    - `X-GitHub-Api-Version: 2022-11-28`
    - `User-Agent: newspaper-cron` (GitHub refuses requests without one; it carries no personal data)
    - `Content-Type: application/json` is allowed; no other headers.
  - `init.body`: a JSON string equal to `{"ref":"main","inputs":{"mode":"run"}}`.
- `default`: `{ scheduled(controller, env, ctx) }`.
  - `scheduled` is async: it calls `fetch(url, init)` exactly once with what `dispatchRequest(env)` returns, and the promise it returns settles only after the response has been checked. (It does not hand the call only to `ctx.waitUntil`, so a failure reaches Cloudflare as a failed cron invocation.)
  - Status 204: resolves.
  - Any other status (200 included): rejects with an `Error` whose message contains the numeric status (for example `GitHub dispatch failed: 401`). The message never contains the response body or the token.
  - The same request is sent for both crons; `controller.cron` is not used to change it.
- No `fetch` handler, or one that answers every request with status 404 and calls nothing. The Worker has no public HTTP surface that can start a run.
- It never writes the token to the console, in any path (success, failure, thrown error).

## `wrangler.toml`

- `name = "newspaper-cron"`
- `main = "worker.js"`
- `compatibility_date = "YYYY-MM-DD"` (a fixed date)
- `[triggers]` `crons = ["37 23 * * *", "37 0 * * *", "27 1 * * *"]`. Cloudflare crons are UTC: 23:37 UTC is 05:07 IST the next day, 00:37 UTC is 06:07 IST, and 🆕 01:27 UTC is 06:57 IST ("Morning start" below).
- No `account_id`, no token and nothing secret-looking. `GH_TOKEN` is a Worker secret that only Kirushanth sets.

## Morning start (issue O8) 🆕

A third cron, `27 1 * * *` (06:57 IST), starts the morning check and the digest instead of the edition. It replaces the "same request for both crons" rule above only for this cron.

- `[triggers]` `crons = ["37 23 * * *", "37 0 * * *", "27 1 * * *"]`.
- `dispatchRequests(cron, env)`: pure, no I/O. For `27 1 * * *` it returns two `{ url, init }` items, in this order: `morning.yml`, then `digest.yml`, at `https://api.github.com/repos/marvindeepthought/newspaper/actions/workflows/<file>/dispatches`, same method and headers as `dispatchRequest(env)`, body exactly `{"ref":"main"}`. For any other cron it returns `[dispatchRequest(env)]`.
- `scheduled` sends every item for `controller.cron`, each tried even when another fails or its `fetch` throws, and settles after all of them. If any did not answer 204 it rejects with one `Error` naming each failed workflow file and its status (or `network error`), never the body or the token.
- A missing `GH_TOKEN` rejects before any call, as before.

## Setup (Kirushanth, one step at a time)

1. **Make the GitHub token.** GitHub, Settings, Developer settings, Personal access tokens, Fine-grained tokens, Generate new token.
   - Name: `newspaper-cron`. Expiration: pick a date (for example 90 days) and note it; when it lapses the Worker's calls fail with 401 and GitHub's own schedule is the only trigger until a new token is set.
   - Resource owner: `marvindeepthought`. Repository access: **Only select repositories**, `newspaper`.
   - Repository permissions: **Actions: Read and write**. Nothing else (GitHub adds Metadata: read-only by itself).
   - Generate, and copy the token. It is shown once. Don't paste it anywhere else.
2. **Log wrangler in.** In a terminal, from the `scheduler/` folder of a checkout of `main`: `npx wrangler@4.173.1 login` (a browser window opens for the Cloudflare account).
3. **Deploy.** `npx wrangler@4.173.1 deploy`. It prints the 🆕 three cron schedules. (Or, in the dashboard: Workers & Pages, Create, a Worker named `newspaper-cron`, paste `worker.js`, then add the 🆕 three cron triggers under Settings, Trigger events.)
4. **Set the token.** `npx wrangler@4.173.1 secret put GH_TOKEN`, and paste the token at the prompt. (Dashboard: the Worker's Settings, Variables and secrets, add a **Secret** named `GH_TOKEN`.)
5. **Check the next cron.** Dashboard: Workers & Pages, `newspaper-cron`, Settings, Trigger events lists all 🆕 three crons. After 05:07 IST, the Worker's logs (or its cron events) show the invocation as success or error, and the repo's Actions tab shows a `daily.yml` run started by `workflow_dispatch`.

Don't test it by calling the Worker's scheduled handler by hand: every invocation starts a real `run` that spends the live key.

## Threat note

- The token can start **any** workflow in this repo, not only `daily.yml`, including `dev-run.yml`, which spends the dev key. The Worker only ever calls `daily.yml` with `mode: run`, `morning.yml` and `digest.yml`; the dev-run budget caps (run and month caps in the meter) still apply to anything started with it.
- The token sits as a Cloudflare secret: anyone with access to his Cloudflare account could use it. It can be revoked any time from GitHub's token page, which stops the Worker at once.
- The Worker never logs the token, and its errors carry only the HTTP status.

## GitHub's schedule stays as a backup

`daily.yml` keeps its own `schedule` trigger. When it fires late, the 6:07 rule in `daily.yml` (a `run` whose date's edition is already live plans `action=skip`) makes it a no-op, and the same rule makes the Worker's 06:07 call skip when the 05:07 run has already published.
