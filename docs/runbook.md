# Runbook 🆕

What to do when a check in Monday's Health section (issue O9, ops/README.md) or a failure email needs something. One heading per check; the section links here. Thresholds are in `config/health.toml`. Undoing a change: docs/rollback.md.

"Ask a thread" means telling an agent in the project. Agents can read runs, logs and the `data` branch, but can't start a workflow, change a secret or open the Cloudflare dashboard, so those steps are Kirushanth's.

## Edition live by 7 AM

- **Means:** on the days named, the edition went live after 7:00 IST, or never did.
- **First:** Actions, `daily`, open that day's run. Its summary page gives the one-line reason.
- **If it started late:** go to "Edition started by the Worker".
- **If it started on time and failed:** the summary names the step. A `cost-cap` line means the day's budget stopped it; anything else, ask a thread.
- **To publish a missing day today:** Actions, `daily`, Run workflow on `main`, mode `run`.

## Edition started by the Worker

- **Means:** the Cloudflare Worker didn't start `daily` near 5:07 IST. GitHub's own schedule may still have, hours later.
- **First:** Cloudflare dashboard, Workers, `newspaper-cron`, Logs. `401` means its GitHub token expired: make a new one and set it (scheduler/README.md, Setup steps 1 and 3). `403` or `404` means the token lost its access to the repo.
- **No invocation at all:** check that the three cron triggers are still listed under Settings.
- **Meanwhile:** start `daily` by hand, as above.

## Stories per edition

- **Means:** editions came out with fewer than 15 stories.
- **First:** look at "Stories lost to one cause" in the same section. If that is high too, fix it first.
- **If little was lost:** too few stories were selected. Ask a thread for the week's selection counts by feed and topic. A new feed or a changed threshold needs Kirushanth's OK.

## Stories lost to one cause

- **Means:** a large share of the chosen stories never reached the edition, mostly for the reason named.
- **A thin source:** the page or feed gave too little text. Ask a thread which feeds lead; replacing a feed needs his OK.
- **A failed summary:** ask a thread for the error lines. If one length limit causes most, the limit is a spec change and needs his OK.

## Model cost

- **Means:** a day cost more than $0.50, or the month is heading past $7.
- **First:** ask a thread which step grew, from the week's `cost.jsonl` files.
- **What stops it anyway:** a run stops at its own cap, and Anthropic's Console limit on the production key stops everything. If that limit is hit, no edition is made until it is raised or the month ends.

## Feeds

- **Means:** a feed stopped answering, or answered all week with nothing new.
- **First:** open its address from `config/sources.yaml` in a browser. If it loads, the publisher may be refusing GitHub's servers; wait a day.
- **If it is gone:** ask a thread to propose a replacement. New feeds and hosts need his OK.

## Failed runs on main

- **Means:** a workflow's newest run on `main` failed. Refusals by `guard` are normal and not counted.
- **First:** open the linked run and read the last red step.
- **`ci` is red:** `main` itself is broken. Ask a thread to fix it or revert the last merge (docs/rollback.md) before merging anything else.
- **`deploy-app` is red:** the live site still shows the version before. Re-run it, or ask a thread.

## Morning check and digest on time

- **Means:** the Worker didn't start `morning` or `digest` near 6:57 IST. Healthchecks.io should have emailed on those days if `morning` didn't run at all.
- **First:** the Worker's logs in Cloudflare, as in "Edition started by the Worker"; look at the 01:27 UTC invocation. It names the workflow GitHub refused.
- **"Has never started the morning check":** the Worker was not redeployed after the third cron was added (scheduler/README.md).

## Workflows switched on

- **Means:** GitHub or a person switched a workflow off. GitHub does it to scheduled workflows after 60 days without repository activity.
- **First:** Actions, pick the workflow, Enable workflow. Failure emails for a schedule go to whoever last enabled it, so Kirushanth does this one.
- **If it was switched off on purpose** (`merger` is the auto-merge kill switch, docs/rollback.md), leave it.

## Flaky tests

- **Means:** a test failed and then passed on the same commit.
- **First:** ask a thread to find the cause from the failed attempt's log. Never skip, disable or quarantine the test.
- **"Test not named":** the job failed outside a test, such as a download, or its log is gone. One is noise; a pattern isn't.

## Token expiry

- **Means:** a token is near its end date, or its date was never recorded in `config/health.toml`.
- **The `newspaper-cron` GitHub token:** scheduler/README.md, Setup steps 1 and 3. Without it the edition is hours late.
- **The Cloudflare Pages token:** Cloudflare dashboard, My Profile, API Tokens; then update the repo secret `CLOUDFLARE_API_TOKEN`. Without it nothing deploys.
- **After renewing:** tell a thread the new date, never the token, so it updates the file.

## Bugs

- **Means:** a kind of failure not seen before, one that grew after a merge, or a bug open for more than 21 days. The job files at most 3 draft issues a week, labelled `bug`.
- **New:** open the issue and its newest run. Worth fixing: Kirushanth adds `ready` and a thread takes it. Not worth it: close it; it is listed again only if it comes back. Keep the `bug` label either way: without it the job files the same bug again.
- **After a merge:** the merge named is the likeliest one, not a proven cause. If the app or the edition is broken, revert it (docs/rollback.md); otherwise ask a thread.
- **Back after closing:** reopen the issue. Nothing opens a second one.
- **Decide:** label it `ready` or close it. An open bug nobody will fix hides the others.
- **Reported from the phone:** issues titled `App problem:` count as open bugs. Close them when done.
