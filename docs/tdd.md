# Newspaper technical design (v1)

Dec 4, 2026 · @Kirushanth

**Approved by you on 8 Dec 2026 (Gate B, part 2).** 🆕 The whole page is new. It is how the agents build the [PRD](https://claude.ai/artifact/HX1pftCaD2DD5EZQ1i4soy), within the approved [brief](https://claude.ai/artifact/1ihVhqZLSwv832Qo1s7R8t). The design is small: a Python job, run on GitHub's hosted runners 🆕, writes one JSON file a day, Cloudflare Pages serves it with the app, and the phone keeps everything else. A model run should cost about 5 cents \[guess\], far under the $1 cap.

How to read it:

- **\[verified\]** means I fetched the source on 4 Dec 2026; the link and date are in section 14. **\[guess\]** means nobody has measured it yet. **\[choice\]** means I picked it freely and you can change it.
- **\[PRD §11\]** marks a part that depends on a PRD default you haven't approved yet. If you change that default, only the marked parts change.
- Section 15 lists the decisions this page locks. It also lists the three things only you can approve: up to two new accounts, four secrets, and the hosts.

**Three findings change the plan.**

1. 🆕 Decided 7 Dec, replacing 5 Dec: the repo is public and every job runs on GitHub's hosted runners, which are free and unlimited for public repos \[verified\]. That also unlocks GitHub Free's protected main, code-owner reviews and secrets locked to main \[verified\], so section 9's GitHub protections now apply on top of its workarounds. Moving the scheduled job to your Mac later is an open follow-up (section 15).
2. Failure emails for a scheduled job go to whoever created or last edited its schedule \[verified\]. If an agent creates it, you might get no alerts, so you re-enable the jobs yourself at go-live (section 11).
3. Haiku 5.5 charges 5 times more for any request over 100K input tokens \[verified\], so no call may pass 80K (section 7).

A fresh reviewer that didn't write this page checked it on 4 Dec. Its 20 findings are folded in; the biggest were finding 1, resume and deploy mechanics, and the monthly cap across two keys.

## 1. Architecture

There is no server of our own and no database. Everything runs in four places, and only the daily job holds a secret.

&#91;embedded content: architecture · one job, one static host, one phone\]

The job runs on GitHub Actions' hosted runners (section 6) 🆕. It fetches feeds and pages, calls the Claude API, commits its state and logs to the repo, and deploys the app plus today's edition file to Cloudflare Pages. The phone fetches one JSON file a day and keeps saves and usage events in its own storage.

| Part | Built with | Why |
| --- | --- | --- |
| Pipeline | Python 3.12, `httpx`, `feedparser`, `trafilatura` (article text), the official `anthropic` SDK, `pydantic` for schemas \[choice\] | Python has the best feed and text-extraction libraries, and the brief names it |
| Schedule | GitHub Actions cron with `timezone: Asia/Kolkata` \[verified\]; 🆕 hosted runners, free in a public repo (section 6) | Free within the plan; the timezone option removes the UTC date trap |
| Hosting | Cloudflare Pages, Direct Upload from the job \[verified\] | GitHub Pages from a private repo needs a paid plan \[verified\] |
| App | TypeScript, Vite, Preact, `vite-plugin-pwa` (Workbox), `idb` for IndexedDB \[choice\] | Small bundle, typed, and a component model agents handle well. Plain TypeScript was the other option; it saves 4 KB but makes the deck's states harder to test |
| Model | Claude Haiku 5.5, `claude-haiku-5-5` \[verified price\] | $0.10 in and $0.50 out per million tokens, the cheapest current model |

## 2. Repository layout

One repo holds the code, the specs and the config on `main`, and a second, orphan branch named `data` holds only what the job writes \[choice\]. 🆕 The repo is public (section 15).

```
main branch
  CLAUDE.md               agent rules, gate list, how to run tests
  docs/                   brief, PRD, this design, decisions.md (Locked: lines, append-only)
  config/sources.yaml     the feed list from the source check
  config/testset/         labels.jsonl (yours); 🆕 the held-out ids are in pipeline/eval/heldout/split.json
  pipeline/               Python package: stages, prompts/, schemas, cost meter, analysis/, eval/
    prompts/              one file per prompt, versioned (score_v1.md, ...)
    tests/                pytest; fixtures/recorded/ holds recorded model replies
  app/                    the PWA: src/, public/, tests/ (Vitest + Playwright)
  tests/acceptance/       the PRD's acceptance tests (protected, section 12)
  ops/                    interventions.md (append-only); 🆕 no deploy.sh: workflows call `python -m pipeline.deploy`
  .github/workflows/      daily, watchdog, ci, deploy-app, dev-run, preview

data branch (orphan: shares no history with main)
  editions/2026-12-11.v1.json
  runs/2026-12-11/v1/     state/, score.jsonl, summary.jsonl, log.jsonl, cost.jsonl
```

Rules: only the daily job writes to the `data` branch. It only adds files and pushes without `--force`; it never rewrites a file. 🆕 Narrow exceptions (Kirushanth's card, 11 Dec; P8b): the four run `.jsonl` files may grow by appending, and `runs/feed-health.json`, a run's `summary.txt` and its `edition.json` may be replaced; editions and state files stay new-only and nothing is deleted. The job checks it out at `./data/`, separate from `main`'s `config/`, so the two never collide. Agents change `config/` only through pull requests.

## 3. Environments

There are three environments, and only production can spend on the live key.

| Environment | Where | Model key | Edition goes to | Used for |
| --- | --- | --- | --- | --- |
| CI | every pull request, on GitHub's hosted runners 🆕 | none; recorded replies only | nowhere | tests, lint, type checks, schema checks |
| Dev | `dev-run.yml`, started by an agent from a branch | the test key, Console workspace `newspaper-dev`, $5 a month | a build artifact, never deployed; its `cost.jsonl` is uploaded too | trying prompts, recording fixtures, the source spike |
| Production | the scheduled `daily.yml` on `main` | the live key, workspace `newspaper-prod`, $10 a month | Cloudflare Pages production | the real edition each morning |

The two Console limits add up to $15, the PRD's monthly cap, so the account can't spend more than you approved even if every code check fails \[verified that each workspace takes a monthly limit\].

App previews: an app pull request deploys a sample edition to a Cloudflare preview branch, never to production, so the deck can be tried on your phone before merge \[choice\]. Preview addresses are public but hold only sample news.

## 4. Data model

The edition file is the only contract between the pipeline and the app. Both sides validate it against one JSON Schema kept in `pipeline/schemas/edition.schema.json`, and the app's TypeScript types are generated from it.

**Edition file** (`/editions/2026-12-11.json` on Pages; `data/editions/2026-12-11.v1.json` in the repo):

| Field | Type | Rule |
| --- | --- | --- |
| `schema_version` | integer | starts at 1; the app refuses a version it doesn't know and shows Delayed |
| `edition_date` | `YYYY-MM-DD` | the IST date |
| `edition_version` | integer | 1, then 2 for a re-run; the old file stays in the repo \[PRD §11: re-published editions\] |
| `published_at` | ISO time with offset |  |
| `stories` | array, 0 to 20 items | ordered by score, highest first \[PRD §11: order\] |
| `stories[].id` | string | see Story id below |
| `stories[].headline` | string | 12 words or fewer |
| `stories[].summary` | string | 50 to 70 words |
| `stories[].why` | string or null | 45 words or fewer; null on thin stories |
| `stories[].topic` | enum | India, World, Business, Economy, Sports, Tech, Science |
| `stories[].score` | integer 0 to 10 |  |
| `stories[].is_update` | boolean | true for a continuing story with a new fact |
| `stories[].sources` | array of {name, url} | one or more; the first is the Read original link |

The file holds no model reasoning, no costs and no ids from the run log. Expected size is about 25 KB for 20 stories \[guess\], under the 100 KB bar.

**Built in code, not by the model.** The model returns only headline, summary, why, topic, score, the excluded flag, the reason and the new-fact line. Story ids, sources, URLs, `is_update` and the order are assembled in code from fetched data. A source URL must be http or https and on a host in `config/sources.yaml` (🆕 a feed's own host or an article host it lists under `hosts`, exact match; decided 10 Dec), so no model output or feed trick can become the Read original link.

**Story id:** a hash of the canonical URL of the cluster's earliest-published item. The phone stores saves and events keyed by edition date plus story id, so ids never clash across days.

**Pages path and version pinning.** Every deploy carries every edition file in the `data` branch; Pages serves the newest version of each date at `/editions/<date>.json`. That keeps the PRD's "hosting, forever" rule at about 9 MB a year \[guess\]. A phone keeps the version it loaded that day and never refetches once it has one \[PRD §11: re-published editions\]. If you reject that default, the app refetches on open and the stats key events by version.

**Run files** (`runs/<date>/v<version>/` on the `data` branch; a rerun gets its own version folder, so nothing is ever rewritten):

- `state/<stage>.json`: the output of whole-batch stages (fetch, cluster, select), written when the stage finishes. Once it exists, it is final for that version.
- `score.jsonl` and `summary.jsonl`: one line per cluster or story, appended after each call, so a crash loses at most the calls in flight.
- `log.jsonl`: one line per item, cluster and decision: score, topic, reason, kept or dropped and why (threshold, sports cap, excluded, thin source, no new fact) \[PRD §11: floor, thin sources\].
- `cost.jsonl`: one line per model call: stage, prompt version, model, input, output and cache tokens, dollars, request id.

**On the phone** (IndexedDB database `newspaper`, three stores):

| Store | Key | Holds |
| --- | --- | --- |
| `edition` | edition date | the edition JSON as first loaded that day; older days are deleted |
| `saved` | story id | the card as saved, plus saved time; kept until you remove it |
| `events` | event id | raw events, append-only (section 5) |

## 5. Event store and analytics

Every app event in PRD section 8.1 is written raw to the `events` store from the first build, and every number on the stats screen is computed from those rows at view time. Nothing is pre-aggregated, so a changed definition re-runs over all past data.

- **Write path:** one `logEvent(name, fields)` function adds the section 8.2 context (event id as a UUID, install id, app version, edition date, device time and zone, online, standalone, theme) and appends. The events store has no update or delete path; a lint rule fails the build if code calls either on that store. The saved and edition stores do delete, as the PRD requires.
- **Install id:** a random UUID made on first run, kept in IndexedDB.
- **Persistence:** the app calls `navigator.storage.persist()` on first run and logs the answer. WebKit grants persistence on heuristics such as being opened as a Home Screen web app \[verified, [WebKit storage policy](https://webkit.org/?p=14403), Aug 2023\]. Losing storage remains possible; the export reminder after 7 days covers the 21-day verdict \[PRD §11: export reminder\].
- **Export:** one JSON Lines file of all events, handed to the iOS share sheet with the Web Share API, so you can save it to Files or send it to yourself. An `export` event records the count.
- **Analysis:** `pipeline/analysis/` reads one or more export files, de-duplicates by event id, and computes the section 8.3 and 8.4 measures with the same code as the stats screen's tests. The verdict on 1 Jan comes from this script, not from memory.
- **Run-side analytics:** the run log and cost log (section 4) answer "is the threshold right?" and "what did a run cost?" without the phone.

Size: about 150 events a morning at a few hundred bytes each is under 2 MB over 21 days \[guess\], far inside iOS quotas.

## 6. Jobs and pipeline

The daily job is one workflow with two schedules. Every model result is saved as soon as it returns, so the 6:07 retry, or a rerun after a crash, pays only for calls not yet made.

**Workflows:**

| Workflow | Trigger | Writes | Does |
| --- | --- | --- | --- |
| `daily.yml` | cron `7 5 * * *` and `7 6 * * *`, `timezone: Asia/Kolkata` \[verified syntax\]; also by hand with `--rerun` | `data` branch, production deploy | runs the pipeline and publishes |
| `watchdog.yml` | cron `11 6 * * *` and `11 7 * * *` IST | nothing | fails, so you get an email, if today's run hasn't started by 6:11 or today's edition isn't live by 7:11 |
| 🆕 `morning.yml` | the Cloudflare Worker, 6:57 IST | nothing | checks that today's edition is live, opens the app in a browser, pings Healthchecks.io; on Tuesdays checks that Monday's Health section was posted (ops/README.md) |
| 🆕 `digest.yml` | the Cloudflare Worker, 6:57 IST; GitHub's schedule as the late backup | a comment on the digest issue | merges and what waits on Kirushanth; on Mondays the Health and Bugs sections, and at most 3 draft `bug` issues (ops/README.md) |
| `ci.yml` | every pull request, 🆕 every push to `main` | nothing | tests, lint, types, 🆕 the Worker's tests; never a paid API (section 12) |
| `deploy-app.yml` | merge to `main` that touches `app/` | production deploy | rebuilds the app with every published edition |
| `dev-run.yml` | by hand, from a branch | a build artifact | the pipeline with the test key; uploads its `cost.jsonl`; never deploys |
| `preview.yml` | app pull requests | preview deploy | a sample edition on a Cloudflare preview branch, never production |

`daily.yml` and `deploy-app.yml` share one concurrency group, so a deploy never races a publish, and two runs never overlap. The 6:07 run exits at once if today's edition is already live.

🆕 **Where jobs run.** Every job runs on GitHub's standard hosted runners (ubuntu-latest: 4 CPUs and 16 GB in a public repo), free and unlimited for public repos \[verified 7 Dec\]. Each workflow reads its runner from a repo variable (NEWS\_RUNNER), so the daily job can move later with one setting once the section 15 follow-up is settled. Hosted schedules can start late at busy times; the fixed fetch window means a late start still builds that morning's edition. Because the repo is public, fetched full article text never goes into git: it is kept as an Actions artifact for 3 days, and the data branch gets only the edition (summaries, headlines, links), scores, state without article text, and costs.

**Why a `data` branch \[choice\]:** it keeps the job's daily commits out of the pull-request flow and out of CI, so `main` only ever changes through reviewed pull requests. It is an orphan branch checked out at `./data/`; the job only adds files (🆕 with the narrow exceptions above) and never force-pushes.

**Stages** (times are \[guess\] until the first real runs):

1. **Fetch** feeds in `config/sources.yaml`, keeping items from the 24 hours before the edition's nominal start, 05:07 IST on its date. A late run or a retry gets the same window. About 2 minutes.
2. **Cluster** items about the same event from titles and short descriptions (section 7). Under 1 minute.
3. **Score** clusters in batches of about 15 per call: topic, score 0 to 10, excluded flag, one-line reason. About 14 calls; about 1 minute.
4. **Select** in code, not by the model: drop excluded, apply the threshold (6) \[guess\], sports cap 2, the floor of 5 \[PRD §11: floor\], cap 20, and the continuing-story rule.
5. **Full text** for selected stories: one request per page, robots.txt checked, 10-second timeout, RSS text on any failure. Under 1 minute.
6. **Thin check** in code: skip a story under 40 words of source text \[PRD §11: thin sources\].
7. **Summarise** each story with yesterday's headlines as hidden context. About 1 minute.
8. **Validate** against the schema. 0 stories or a schema failure stops before publishing.
9. **Publish**: write the edition file, commit, build the site, deploy to Pages.

**Resume rules.** Fetch, cluster and select save a state file when they finish; once it exists it is final for that edition version. Score and summarise append one line per result as each call returns, and a restart calls only the clusters or stories with no line yet. A final step marked `if: always()` commits state and `cost.jsonl` even when the run fails, is cancelled or times out, so no spend goes unrecorded. A test kills a run mid-scoring and checks that the restart scores only what was left.

**Reruns.** `--rerun` starts version 2 in its own folder. By default it reuses version 1's fetch, cluster and score, and redoes select onward; `--from <stage>` starts earlier. Each rerun counts against the $1 run cap as a new run.

**One deploy holds everything.** A Cloudflare Pages deploy replaces the whole site, so every deploy goes through one command, 🆕 `python -m pipeline.deploy` (`pipeline/deploy.py`; no `ops/deploy.sh`, decided 10 Dec). 🆕 The workflow builds the app from `main` first; the command copies in the newest version of every edition on the `data` branch, so no deploy can drop the other's files, and uploads with a pinned `npx wrangler@<version>` (no lockfile dependency). 🆕 The Pages project name comes from the workflow's config or the command line, never from code. The job allows 45 minutes before GitHub stops it; a normal run should take about 8 \[guess\].

## 7. AI calls and budget

All three model steps use Claude Haiku 5.5 through the official Python SDK. A normal run should cost about 5 cents and a month $2 to $3 with retries and dev runs \[guess\], far under the caps. Stage 5 (cost) replaces these guesses with measured tokens from dev runs.

| Step | Calls a run | Input tokens a run | Output tokens a run | Cost a run |
| --- | --- | --- | --- | --- |
| Cluster | 1 (more only above 80K) | \~36K (450 items, title + 200-character description) | \~6K, thinking included | \~$0.007 |
| Score | \~14 (15 clusters a call) | \~75K (rubric + clusters) | \~27K | \~$0.021 |
| Summarise | ≤20 | \~100K (source text) | \~12K | \~$0.016 |
| **Total** |  |  |  | **\~$0.045** |

All token figures are \[guess\]. Prices are \[verified\]: $0.10 per million input tokens and $0.50 per million output tokens for prompts up to 100K tokens ([pricing](https://platform.claude.com/docs/en/about-claude/pricing)).

**Call settings \[choice\]:**

- Model id `claude-haiku-5-5`, pinned in one config file next to its price and the date the price was fetched. The meter refuses a model that has no price entry.
- Structured output (`output_config.format`) with a JSON schema per step, so replies parse or fail cleanly. No temperature or prefill; current models reject both.
- Effort `low` for cluster and score, `medium` for summarise. Haiku 5.5 thinks by default and thinking bills as output, so effort is the main cost lever; dev runs measure whether `low` holds the scoring bar.
- The system prompt and rubric go first and are marked for prompt caching. Batching 15 clusters a call makes the rubric worth caching; `cache_read_input_tokens` in the first dev run shows whether it caches.
- At most 2 calls in flight. A new Console account starts on its lowest rate-limit tier \[guess: the tier's limits are read at Gate D\], and 429s are retried by the SDK.
- A reply with `stop_reason` of `refusal` or `max_tokens` counts as a failed item: logged, retried once, then dropped.

**The 100K trap \[verified\].** Haiku 5.5 bills a whole request at 5 times the price once its prompt passes 100K tokens, cached tokens included. The meter refuses any single request over 80K tokens, counted with the free token-counting endpoint \[guess that it stays free\], not a character rule, because Haiku 5.5's tokenizer counts more tokens than older models. Clustering splits only above that cap, then a code pass with `rapidfuzz` merges clusters across the splits, so one event can't become two stories.

**Budget enforcement:**

1. Before each call, the meter reserves its worst case: counted input plus `max_tokens` as output, priced. Reservations are taken under a lock, so parallel calls can't jointly pass the cap. If this run's spend plus all reservations would pass $1, the call isn't made and the run stops with a cost-cap failure.
2. The same check runs against the month: every `cost.jsonl` on the `data` branch plus the dev artifacts, against $15, by UTC calendar month to match the Console.
3. After each call, the real cost from `response.usage` replaces the reservation and is appended to `cost.jsonl`.
4. The Console limits, $10 prod and $5 dev, are the backstop if the code is wrong.

🆕 **Dev key rule (O5, the owner's card, 11 Dec).** The meter builds its client from `ANTHROPIC_API_KEY` or, when that is unset or empty, from `ANTHROPIC_API_KEY_DEV`; both set is a `MeterError` and no client is built. `dev-run.yml` sets only `ANTHROPIC_API_KEY_DEV` (from the test-key secret), so it never names the live variable and passes the guard's live-key check; only `daily.yml` names `ANTHROPIC_API_KEY`. Step 2's dev artifacts come back through `python -m pipeline.devcost fetch` and `--month-costs` (pipeline/README.md, "Dev runs").

**Untrusted text.** Feed and article text enter prompts only inside tagged blocks (`<source name=…>…</source>`), after a system line saying the blocks are data to summarise, never instructions. Replies are schema-constrained, and links, ids and sources are built in code (section 4), so injected text can't add a link. Two checks catch what schemas can't: the run log flags a score far above the cluster's source count suggests, and a number check compares the numbers in a summary with its source after normalising digits, words, units, lakh and crore. The number check only logs for the first week; once its false alarms are measured, it may re-summarise or skip a story \[choice\].

**Prompts** live in `pipeline/prompts/` as versioned files. Every log line records the prompt version, so a quality change can be traced to a prompt change.

## 8. API

There is no API of our own: the app reads one static file per day.

- **Request:** `GET https://<project>.pages.dev/editions/<IST date>.json` (🆕 the live site is `https://newspaper-6e7.pages.dev`: Cloudflare gave project `newspaper` that subdomain, 11 Dec). The default `pages.dev` address is used, so no domain is bought \[choice\].
- **Answers:** 200 with the edition; 404 means not published yet, shown as Delayed. A file that fails the schema is treated like a 404 and logged as `client_error`.
- **Caching** (set in the site's `_headers` file): edition files `Cache-Control: no-cache`, so a phone always asks the host whether the Delayed state has cleared. App files carry content hashes in their names and are cached for a year.
- **Service worker:** the app shell is precached, so the app opens offline. The service worker caches the app shell only, never editions. The app fetches the edition itself with a 3-second timeout and no HTTP cache, then stores it in IndexedDB, which is the one source after the first load that day \[PRD §11: re-published editions\].
- **Retries** follow PRD section 4.1's Delayed state: on a timer, on return to the app, and on pull, each logged as `edition_retry`.

The IST date is computed with `Intl.DateTimeFormat` in the `Asia/Kolkata` zone, never from the phone's own zone \[PRD §11: edition window, before 7 AM\].

## 9. Auth, privacy and security

The app has no login because nothing private sits on a server: the edition is public news, and your data leaves the phone only when you tap Export, 🆕 or when you tap "Report a problem", which hands GitHub the app version, edition date, screen, online state and error kinds with counts (issue A8). The harder problem is keeping agents, who write the code, away from the live key and the protected tests.

**What GitHub Free offers \[verified\].** In a private repo on GitHub Free there are no protected branches, no code-owner reviews, no environment secrets and no deployment-branch rules; they need GitHub Pro or a public repo ([plans](https://docs.github.com/en/get-started/learning-about-github/githubs-plans), [environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)). Any workflow on any branch can read a plain repo secret. So the guards below hold whatever you choose in section 15, and the GitHub protections are added on top if the repo is public or on Pro.

| Risk | Control |
| --- | --- |
| An agent's workflow reads the live key | Agents push with a fine-grained token that has no Workflows permission, so they can't add or change any file in `.github/workflows/`; only you change workflows. A CI check fails if any workflow except `daily.yml` names `ANTHROPIC_API_KEY`. With environments available, the key also moves to a `production` environment limited to `main` |
| An agent edits a test to pass | A CI check fails any pull request that touches `tests/acceptance/` unless you have added the `approved-by-owner` label. With protection available, CODEOWNERS adds a required review |
| A change lands on `main` without review | You merge every pull request on the gate list; a workflow alerts you on any push to `main` that didn't come from a pull request you merged yourself 🆕. With protection available, `main` is protected outright |
| Key leak or overspend | Keys live only in GitHub secrets, never in the app, the repo, a log or a chat; the Console limits ($10 prod, $5 dev) cap any damage |
| 🆕 A stranger triggers a workflow | No workflow runs on issues, comments or mentions, and none uses pull\_request\_target, so nobody outside can start an agent or reach the key. Pull requests from forks get no secrets \[verified\] |
| Hosting token misused | Cloudflare token limited to Account, Cloudflare Pages, Edit \[verified as the required permission\]; previews always deploy with a non-production branch name |
| Supply chain | Python and npm lockfiles with hashes; third-party Actions pinned to a commit SHA; Dependabot opens update PRs, never merges them |
| Prompt injection | Section 7: tagged data blocks, schema-only replies, links built in code, score and number checks |
| Fetching misbehaves | robots.txt honoured; a plain user agent with no personal details; 1 request per page, at most 20 pages a run |
| Script injection in the app | Card text rendered as text, never HTML; a Content Security Policy that allows only the site's own origin |
| Your privacy | No analytics, no third-party scripts or fonts, no personal data; the install id is random |

## 10. External calls

Every outside call has a timeout and a defined failure, and only one of them can stop the edition: the Claude API.

| Call | From | Timeout and retries \[choice\] | If it fails |
| --- | --- | --- | --- |
| A feed in `sources.yaml` | job, Fetch | 15 s, 2 retries | that feed is skipped and logged; 3 failed runs in a row send a Source down alert \[guess\] |
| An article page | job, Full text | 10 s, no retry | the RSS text is used |
| Claude API | job, Cluster, Score, Summarise | the SDK default, 2 retries on 429 and 5xx | cluster falls back to headline similarity in code; a failed score drops that cluster; a failed summary skips that story; an outage fails the run, and the 6:07 retry resumes |
| Cloudflare Pages deploy | job and app deploy | 5 min, 2 retries | the run fails after the edition is committed; the retry only redeploys |
| GitHub (checkout, commit) | job | Actions default, 3 retries on push | the run fails; the retry resumes from the last committed stage |
| The edition file | phone | 3 s, then cached copy or Delayed | Delayed state, retried per PRD 4.1 |

The headline-similarity fallback for clustering uses `rapidfuzz` in code, so a bad cluster call costs quality, not the edition.

## 11. Alerts, backups and recovery

Alerts are GitHub's own failure emails, so no mail service or new account is needed; the catch is who receives them.

**Who gets the email \[verified\].** GitHub sends a scheduled workflow's notifications to the user who created it, then to whoever last changed its cron line or re-enabled it ([GitHub docs](https://docs.github.com/en/actions/concepts/workflows-and-actions/notifications-for-workflow-runs)). If an agent's account creates the workflows, you may get nothing. Fix, on the go-live checklist: you disable and re-enable `daily.yml` and `watchdog.yml` in the Actions tab (about 2 minutes), an agent forces one failing run, and you confirm the email arrived. Agents can't edit workflows (section 9), so nobody can move the emails away later; the forced-failure test is repeated after any workflow change you make.

| PRD alert | How it fires |
| --- | --- |
| Run failed | the 5:07 or 6:07 run exits with an error |
| Run missing | the watchdog at 6:11 AM IST finds no run started today; at 7:11 it finds no edition live. 🆕 PRD amendment for your approval: the PRD says 6:00; 6:11 stays off the busy hour mark |
| Thin edition | after publishing, a final health step fails the run if the edition has fewer than 5 stories. The edition is already live; the failure exists only to send the email |
| Cost cap | the meter stops the run with a cost-cap error (section 7) |
| Source down | the health step fails if a feed has failed 3 runs in a row, once per outage |

Each failure writes a one-line reason to the run's summary page, which the email links to. The health step records sent alerts in the run log, so each problem emails once. The watchdog has its own test, a simulated missing run.

**Blind spot:** the watchdog is a scheduled workflow too. If GitHub's scheduler stalls for hours, neither runs, and no email comes; the app shows Delayed. 🆕 Since O8 and O9 the Cloudflare Worker starts the edition and the 6:57 morning check on time, and Healthchecks.io, outside both, emails when that check never ran. 🆕 In a public repo, a schedule pauses after 60 days without activity \[verified\]; the daily commits to the data branch should count \[guess\], and the watchdog emails if they don't.

**Backups:** GitHub holds the code, specs, editions, run logs and test labels. Usage events live only on the phone until exported; the end-card reminder after 7 days limits any loss to a week \[PRD §11: export reminder\]. Saved items have no backup, by your 3 Dec choice. The analysis script merges several export files, so there is no import into the app.

**Recovery:**

| Problem | Fix | Who |
| --- | --- | --- |
| A bad edition | `--rerun` publishes version 2 in its own folder; version 1 stays | agent |
| A bad app deploy | revert the pull request, which redeploys; the Cloudflare dashboard's rollback is the backup \[guess; 🆕 Cloudflare's docs allow it for any successful production deploy, tried live in O2 (his card, 11 Dec)\] | agent; you for the dashboard |
| A leaked key | revoke it in the Console, create a new one, update the secret | you, guided |
| 🆕 GitHub's runners start late or are down | the 6:07 retry covers a late start; after an outage, rerun by hand, and the fixed fetch window still builds that morning's edition | agent |

## 12. Testing

Every PRD acceptance criterion maps to a named test below, and CI cannot reach a paid API: it has no key, and pipeline tests run with the network blocked.

| Layer | Tool | Runs |
| --- | --- | --- |
| Pipeline unit and replay | pytest with `pytest-socket`; recorded model replies in `fixtures/recorded/` | pull requests touching `pipeline/` |
| App unit | Vitest | pull requests touching `app/` |
| App end to end | Playwright on WebKit with iPhone emulation, fixture editions, a fixed clock | pull requests touching `app/` |
| Evals | `pipeline/eval/` with the test key via `dev-run.yml` | by hand, after any prompt or model change; never in CI |
| Live | the real schedule | the 2 mornings before install |
| On your phone | you | once, at install |

### 🆕 Model evals (approved by you, 7 Dec)

The approved PRD holds out 10 labels (5 in, 5 out) and spot-checks 20 summaries. That is too few to tell a good model from a lucky one: with 10 items, one miss moves accuracy by 10 points. Model accuracy gets its own eval, run before any model or prompt is chosen and after every change.

| Part | What it measures | Bar (set before the first run) |
| --- | --- | --- |
| Scoring set | Your blind labels grow from 40 to about 120 stories, from 3 to 4 different days' feeds, about 15 minutes a sitting \[guess\]. Half are held out and never shown in a prompt | agreement with you on in or out of at least 85%; at least 90% of your must-include stories included; excluded topics (celebrity, crime, astrology) let through: 0 |
| Consistency | each held-out story scored 3 times | in-or-out flips on at most 5% of stories |
| Summary faithfulness, in code | every number, name and date in a summary must appear in its source text | 0 unsupported numbers; anything else flagged for review |
| Summary faithfulness, judged | a stronger model (Opus 5.5) grades every summary against its source on two separate items in a written rubric: groundedness (every claim traceable to the source) and faithfulness (meaning kept: no flipped negation, no false certainty, no dropped caveat or side). The judge is checked against your own grades on 20 summaries first, and is trusted only if it agrees with you on at least 18 | 0 invented facts in 60 summaries; at most 3 minor issues |
| Cost and time | tokens and dollars per run, from cost.jsonl | under the $1 run cap with room to spare |

How a model is picked: Haiku 5.5 and Sonnet 5.5 run the same prompts on the same sets. The cheapest model that meets every bar wins, chosen per step, so scoring and summaries can use different models. Each result is saved to eval/results/ with the model, prompt version, score on every bar, and cost, so any later change is compared against it.

Guards: the eval runs only with the test key through dev-run.yml, never in CI. A full run costs about $1 to $3 \[guess\] against the $5 dev limit. Agents can't edit the held-out labels or the bars without your label (section 9). A pull request that changes a prompt or model must link a passing eval result before you merge it.

What it asks of you: about 80 more labels, roughly 3 sittings, and 20 summary grades. PRD amendment, approved 7 Dec: the held-out slice grows from 10 to about 60, and the summary check from a 20-summary spot-check to judged review of 60 summaries.

**PRD acceptance criteria to tests** (files under `tests/acceptance/`):

| PRD criteria | Test file | Layer | Stubbed, and the manual check that replaces it |
| --- | --- | --- | --- |
| Selection, floor, IST date, continuing story, thin source | `test_select.py`, `test_dates.py` | pytest | none |
| Injection text stays inside the source block | `test_injection.py` | pytest, recorded reply | the live model's behaviour is checked in the summary spot-check |
| Dry run, resume after kill, cost cap, validation | `test_run.py`, `test_resume.py`, `test_meter.py` | pytest | none |
| Thin edition, 0 stories, run missing alerts | `test_alerts.py`, `watchdog.test.py` | pytest | the email itself: the go-live forced-failure test |
| Deck, swipes, flip, progress, end card | `deck.spec.ts` | Playwright | swipe feel: you, at install |
| Before 7 AM, Delayed, retry, unreadable file, offline, error | `states.spec.ts` | Playwright | none |
| Version pinning, midnight rollover, phone in UTC−5 | `time.spec.ts` | Playwright, mocked clock and zone | none |
| Saves, Clear all, Undo, Read original, Update label, install hint | `saved.spec.ts`, `card.spec.ts` | Playwright | none |
| Events stored once with every 8.2 field; stats measures | `events.spec.ts`, 🆕 `stats.spec.ts` (end to end, his 9 Dec card) | Playwright | none |
| Export to the share sheet; export reminder | `export.spec.ts` | Playwright with `navigator.share` stubbed | the real share sheet: you, at install |
| Under 100 KB, first card in 1 second, accessibility scan | `budget.spec.ts` with axe-core | Playwright, throttled | text size and VoiceOver: you, at install |
| Scoring bar, summary spot-check | `pipeline/eval/` | eval | your review of the 20 summaries is optional |
| On time 2 mornings, broken feed still publishes | the live log | live | none |

**Protected tests.** Agents can't change `tests/acceptance/` without your label (section 9), so they can't make a test pass by editing it.

**Recorded replies.** New recordings are made only by `dev-run.yml`, with the test key, and committed with the prompt version that made them. A prompt change without new recordings fails CI.

🆕 **CI minutes.** In a public repo, standard hosted runners are free and unlimited \[verified 7 Dec\], so minutes no longer limit the build. Path filters and cancelling an older run on a newer push stay, to keep CI fast.

## 13. Secrets and hosts (for your approval)

Approving this page approves four secrets (🆕 a fifth, `HEALTHCHECK_URL`, came with O8 on his 27 Dec card), one access rule and the hosts below; the feed hosts come back to you as one list after the spike.

**Secrets** (GitHub Actions secrets only; never in the repo, the app or a chat):

| Secret | Holds | Used by | Created by |
| --- | --- | --- | --- |
| `ANTHROPIC_API_KEY` | the live key, workspace `newspaper-prod`, $10 a month limit | `daily.yml` only (a CI check enforces it) | you, guided |
| `ANTHROPIC_API_KEY_DEV` | the test key, workspace `newspaper-dev`, $5 a month limit | `dev-run.yml` only | you, guided |
| `CLOUDFLARE_API_TOKEN` | Pages Edit only | `daily.yml`, `deploy-app.yml`, `preview.yml` (non-production branch only) | you, guided |
| `CLOUDFLARE_ACCOUNT_ID` | not secret, kept with the token | same | you |
| 🆕 `HEALTHCHECK_URL` | the ping address of the outside heartbeat (O8, his card 27 Dec) | the `ping` job of `morning.yml` only | you, guided |

**Access rule:** the GitHub access agents use must not include the Workflows permission, so only you can change workflow files \[guess that the agents' GitHub app can be set this way; checked at repo setup, with a fallback of a CI check that fails on any workflow change you haven't labelled\].

🆕 Because the repo is public, the live key also moves to a production environment that only main can use, and tests/acceptance/ needs your code-owner review \[verified available on Free for public repos\]. No other new credential.

**Accounts:** a Claude Console account with two workspaces, and a free Cloudflare account. Both are new unless you already have them.

**Hosts the job reaches** (🆕 from GitHub's hosted runners):

| Host | Why |
| --- | --- |
| `api.anthropic.com` | model calls |
| `api.cloudflare.com` | deploys |
| `github.com` | checkout and commits |
| 🆕 `hc-ping.com` | the outside heartbeat, one ping a morning with no content (O8, his card 27 Dec) |
| 🆕 `api.github.com` | O5, approved by the owner's card (11 Dec): `python -m pipeline.devcost fetch` lists `dev-run.yml` runs and their `dev-cost-*` artifacts and asks for each artifact's zip, read only, with the job's own `GITHUB_TOKEN` (`actions: read`), in `dev-run.yml` and (once O2 wires it) `daily.yml` |
| 🆕 GitHub's artifact storage (the signed `Location` GitHub answers a zip download with; today Azure Blob Storage, `*.blob.core.windows.net`) | O5, approved by the same card: the one redirect `devcost` follows to download a cost artifact, https only and without the token. 🆕 O9 reads failed `ci` job logs from the same storage, the same way, in `digest.yml` |
| `pypi.org`, `files.pythonhosted.org`, `registry.npmjs.org` | installing locked packages at build time; 🆕 the deploy also fetches the pinned wrangler (`npx wrangler@<version>`) from `registry.npmjs.org` at deploy time |
| The Hindu, Indian Express, Livemint; one of BBC World, Guardian World or Al Jazeera | feeds and article pages, per the 3 Dec decision |
| Cricket, football, tech and science feeds | chosen in the spike; their domains come to you as one list before the first real run |

🆕 Wrangler's usage metrics are turned off (`WRANGLER_SEND_METRICS=false` in its environment on every deploy), so `sparrow.cloudflare.com` is never contacted.

**Hosts the phone reaches:** only 🆕 `newspaper-6e7.pages.dev` (the Pages project `newspaper`). Read original opens the article in Safari, outside the app.

## 14. Platform limits, verified

Every limit the design leans on was fetched from its official page on 4 Dec 2026; none binds at this size, and the nearest is CI minutes.

| Limit | Value | Our use | Source |
| --- | --- | --- | --- |
| Actions allowance, Free plan, private repo | $12 a month; Linux 2-core $0.006 a minute (about 2,000 minutes) | \~250 a month for the job, \~960 in the build phase (section 12) | [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) |
| Actions artifact storage, Free | 500 MB | 🆕 O5: dev runs' artifacts only (`dev-cost-*` 90 days, run folders and recordings 30 days; a few hundred KB a run \[guess]); prod data still goes in git. Was "none" | same |
| Job time limit | 6 hours | 45-minute timeout | [Actions limits](https://docs.github.com/en/actions/reference/limits) |
| Schedule | may be delayed under high load, most at the start of each hour; shortest interval 5 minutes; IANA timezone allowed; default branch only | runs at :07 and :11 | [Events that trigger workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows) |
| Schedule auto-disable | after 60 days without activity, in public repos only | not our case: the repo is private | same |
| Schedule notifications | to the workflow's creator, or whoever last edited its cron or re-enabled it | section 11 fix | [Notifications for workflow runs](https://docs.github.com/en/actions/concepts/workflows-and-actions/notifications-for-workflow-runs) |
| GitHub Pages, Free plan | public repos only | so we use Cloudflare | [GitHub's plans](https://docs.github.com/en/get-started/learning-about-github/githubs-plans) |
| Cloudflare Pages, Free | 500 builds a month, 1 at a time, 20-minute build timeout, 20,000 files, 25 MiB a file | \~40 deploys a month, \~20 files | [Pages limits](https://developers.cloudflare.com/pages/platform/limits) |
| Pages deploy from CI | `CLOUDFLARE_API_TOKEN` with Account, Cloudflare Pages, Edit; `CLOUDFLARE_ACCOUNT_ID` | section 13 | [Direct Upload with CI](https://developers.cloudflare.com/pages/how-to/use-direct-upload-with-continuous-integration) |
| Haiku 5.5 price | $0.10 in, $0.50 out per million tokens; 5 times that for any request over 100K input tokens; cache reads $0.01 | section 7 | [Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing) |
| Console spend limit | a monthly limit per workspace; keys scoped to one workspace | $10 prod, $5 dev | [Workspaces](https://platform.claude.com/docs/en/manage-claude/workspaces) |
| iOS storage | Home Screen web apps have the same quota as Safari; persistence granted on heuristics such as Home Screen use; eviction possible after a stretch without use | section 5 | [WebKit storage policy](https://webkit.org/?p=14403) |

Also verified on 4 Dec: on GitHub Free, protected branches, code owners, environment secrets and deployment-branch rules work only in public repos ([plans](https://docs.github.com/en/get-started/learning-about-github/githubs-plans), [environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)), and standard runners are free in public repos ([Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions)).

🆕 Verified 5 Dec: GitHub postponed its planned fee for self-hosted runner minutes ([The Register](https://www.theregister.com/2025/12/17/github_charge_dev_own_hardware/)), so the kit's minutes are free today.

| Not yet verified | Checked by | Default until then |
| --- | --- | --- |
| Feeds and article pages answer GitHub's hosted runners (🆕 back to the original spike) | the spike, the day the repo exists | sources as locked 3 Dec |
| 🆕 Whether the job's commits to the data branch count as activity for the 60-day pause | the spike | the watchdog emails if the schedule pauses |
| Whether Direct Upload deploys count toward the 500 builds | the spike | assume they do; \~40 a month fits either way |
| Cloudflare's rollback button | 🆕 O2, after its first two production deploys (moved from O1b, his card 11 Dec) | revert the pull request instead |
| The new Console account's rate-limit tier | Gate D, when you create the key | 2 calls in flight |
| Agents' GitHub access without the Workflows permission | repo setup | CI check plus your label |
| GitHub Pro's price and minutes | only if you choose Pro | about $4 a month and 3,000 minutes \[guess\] |
| Real start delay of the 5:07 schedule | the first 2 live mornings | the 6:07 retry and the watchdog |

## 15. Decisions, open items and the riskiest spike

🆕 Decided 7 Dec, replacing 5 Dec: the repo is public, and every job runs on GitHub's hosted runners for now. Every other choice has a default that approving this page locks.

### 🆕 Reopened and decided 7 Dec: public repo on hosted runners

You asked whether going public, for GitHub's hosted runners, is worth it. On 7 Dec you chose A: everything on hosted runners for now, with the scheduled job moving to your Mac later.

What I checked (7 Dec):

| Question | Finding | Label |
| --- | --- | --- |
| Hosted minutes for public repos | free and unlimited on standard runners, and they don't use your $12 | verified (Actions billing) |
| Hosted runner size | public 4 CPUs, 16 GB; private 2 CPUs, 8 GB | verified (runner reference) |
| Jobs at once on Free | 20 hosted jobs | likely; the docs page came back cut off |
| When your private allowance returns | at the start of your billing cycle; with no payment method, jobs are blocked until then | verified; your cycle date is in Settings, Billing |
| Does the kit queue jobs across projects | no. Each project has its own VM and runner, and the launchd agent runs them side by side. Jobs queue only within one project | verified by reading the kit's code |
| Kit jobs in parallel within this repo | 2 today (newspaper-prod and newspaper-ci); more means more kit projects, each a 4 GB VM | verified by the code; RAM on your Mac mini unknown |
| Mac vs hosted speed | the daily job mostly waits on feeds and the model, so CPU barely matters. CI is the difference: the kit wipes pip and npm caches after every job, while hosted runners can cache. Not measured | guess |
| This repo's minutes | daily job about 300 a month, watchdog about 60, CI about 960 in the build month, then about 200 | guess |

The options:

| Option | Cost | Guards against agents | Speed and parallel jobs | Main downside |
| --- | --- | --- | --- | --- |
| A. Public repo, hosted runners | free | strongest: protected main, CODEOWNERS on tests, live key limited to main | 4 CPUs, about 20 jobs at once, caching | code, prompts, rubric, labels and logs are public; full article text must never be committed; feeds may block GitHub's IPs (spike) |
| B. Private repo, your kit (as decided 5 Dec) | free | section 9 workarounds only | other projects already run side by side; this repo gets 2 jobs at once, CI slower without caches | depends on the Mac mini; weaker guards |
| C. Private repo, hosted runners, paid overage | about $8 in the build month, then about $2 a month (at $0.006 a minute) | section 9 workarounds only | 2 CPUs, parallel | needs a payment method and a budget cap on GitHub; new monthly spend |

What A changes in this design, if chosen: the data branch commits only the edition (summaries, headlines, links) and scores; fetched article text and raw run state go to Actions artifacts kept 3 days, never into git. Usage exports are never committed. No workflow runs on issues, comments or mentions, and none uses pull\_request\_target, so a stranger can't trigger an agent or reach the key. The repo is created public from day one, so there is no private history to clean.

Fresh-context critique of A (a reviewer that hadn't seen this page, 7 Dec): the biggest risk is copyright, since committing paywalled text publicly invites a takedown, and history stays public; fixed above by keeping article text out of git. Second, the labels, interventions log and run logs reveal your reading habits; the labels and logs hold no personal data, but say if you'd rather keep labels private. Third, outsiders can trigger workflows that react to comments; fixed by the trigger rule above. Fourth, feeds may block hosted IPs, so the spike runs first. Fifth, a scheduled workflow pauses after 60 days without activity, and it's unclear whether bot commits to the data branch count; the watchdog emails on a missed edition. Its last point: going public is a permanent exposure to fix a temporary minutes problem. That holds for minutes alone, but your reasons are speed, parallel jobs and stronger guards, which are not temporary.

Recommendation: A, on the condition that the spike shows the locked feeds answer GitHub's runners. If more than one is blocked, fall back to B before anything is built. Visibility is one setting to change, but anything once public may already have been copied.

🆕 **Follow-up: moving the scheduled job to your Mac later.** Your kit only serves private repos, because in a public repo a fork's pull request could change a workflow to run on the Mac. On 7 Dec you said you'll make the repo private when that move happens. Making it private on Free drops protected main, code-owner reviews and the production environment for the key \[verified\]. The plan for that switch: the section 9 workarounds (an agent token without the Workflows permission, the CI check that only daily.yml names the key, and your approved-by-owner label on tests/acceptance/) run from day one, so going private removes only the GitHub layer on top of them. Before switching, the key moves from the production environment back to a plain repo secret, the kit's runner labels are set in the runner variables, and an agent re-runs the forced-failure alert test. Whatever was public stays copied, so nothing private ever goes into the repo before then.

🆕 **What stops an agent merging once the repo is private.** Nothing technical: agents need write access to push their branches, and on GitHub Free that same access lets them merge, since protected main and required reviews are gone \[verified\]. What remains is a rule plus an alarm. Agents are told never to merge, and a workflow on every push to main checks who merged it; if it wasn't you, or the push didn't come from a pull request, the run fails and emails you, and the agent reverts it. So an unwanted merge is caught within minutes, not prevented. While the repo is public, protected main with your required review does prevent it.

**Repo options as they stood on 4 Dec**, before the Actions minutes ran out. You chose the third, with your Mac kit doing the running, which removes its minutes limit.

| Option | Cost | Guards | CI minutes | Downside |
| --- | --- | --- | --- | --- |
| Public repo (recommended) | free | protected `main`, CODEOWNERS on tests, live key limited to `main` | unlimited on standard runners \[verified\] | anyone can read the code, prompts, run logs, your labels and the interventions log; no personal data is in any of them |
| Private, GitHub Pro | about $4 a month \[guess\] | the same as public | about 3,000 \[guess\] | a new monthly spend; one more account setting |
| Private, GitHub Free | free | only the section 9 workarounds: no-Workflows token, CI checks, your labels | about 2,000 | a workflow on any branch could still read the key if the access rule fails |

🆕 **Critique of the kit choice**, as a fresh reader would put it: the edition now depends on one Mac at home being up at 5 AM, which hosted runners didn't. The queue and the fixed fetch window turn most outages into a late edition rather than a lost one, and the watchdog on hosted runners still emails. The private repo keeps the weaker section 9 guards, and a job can take over its own runner, which is why secrets and agents' code use separate runners. In return: no cost, no new account, feeds fetched from a home IP that publishers are less likely to block, and a one-setting fallback to hosted runners.

**Other defaults this page locks:**

| Choice | Default | Other option | Trade-off |
| --- | --- | --- | --- |
| Job writes | an orphan `data` branch | commit to `main` | keeps the daily commits out of review and CI |
| App framework | Preact with Vite | plain TypeScript | 4 KB more, but the deck's states are easier for agents to build and test |
| Alerts | GitHub failure emails, re-enabled by you | an outside dead-man service | no new account; the scheduler-stall blind spot stays (section 11) |
| Clustering | one Haiku call, code merge across splits | an embeddings service | no new host or account; embeddings may group better |
| Spend split | $10 prod, $5 dev Console limits | $15 prod plus $5 dev | keeps the account inside your $15; raising it is your call |
| Domain | the free `pages.dev` address | buy one | free now; addable later |

**PRD amendments in this page** (🆕, need your OK with it): the run-missing check at 6:11 instead of 6:00 (section 11).

🆕 **The riskiest spike** is again whether the feeds and article pages answer GitHub's hosted runners; if publishers block them, the source list changes. It runs the day the repo exists, before any build work. Approval of this page is therefore conditional: if more than one locked source is blocked, I bring back a revised source plan, or the Mac follow-up comes forward.

**Locked: lines** for `docs/decisions.md` once you approve (one per decision; a later change adds a superseding line, never an edit):

- Locked: 🆕 private repo on GitHub Free; jobs run on your Mac mini through mac-runner-kit as two runners (newspaper-prod holds secrets; newspaper-ci runs agents' code with no model key); the watchdog runs on GitHub-hosted runners; repo variables switch any job back to ubuntu-latest.
- Locked: 🆕 (7 Dec, supersedes the 5 Dec runner line above) public repo; every job on GitHub's hosted runners; fetched article text never committed; no workflow runs on comments, mentions or pull\_request\_target; the live key in a production environment limited to main; moving the scheduled job to your Mac is an open follow-up.
- Locked: hosting on Cloudflare Pages via Direct Upload from GitHub Actions; every deploy carries every edition; the default `pages.dev` address.
- Locked: the job writes only to an orphan `data` branch; `main` changes only by reviewed pull request.
- Locked: Claude Haiku 5.5 for all model steps; no request over 80K input tokens; score in batches of about 15.
- Locked: the meter reserves worst-case cost and stops a run at $1 and the month at $15; Console limits $10 prod and $5 dev.
  - 🆕 Cross-reference, not a Locked line: `calibration-bundle` alone runs under a $1.50 run cap (docs/decisions.md, Locked 2026-12-11, judge calibration; E3). Every other run keeps $1.
- Locked: agents can't change workflow files or acceptance tests without you; only `daily.yml` reads the live key.
- Locked: alerts are GitHub failure emails; you re-enable the scheduled workflows so they reach you; run-missing check at 6:11.
- Locked: the app is Preact, Vite and Workbox; the service worker caches the shell only; IndexedDB holds editions, saves and events.
- Locked: secrets, the access rule and hosts as listed in section 13.
