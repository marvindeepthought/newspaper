# Decisions

Every locked decision, newest last. A line is never edited; a later line supersedes it. Source docs: docs/brief.md (decision log), docs/prd.md, docs/tdd.md.

## From the brief's decision log

- 2026-12-03, **Locked:** learning build for your own use, not a business. (Section 1)
- 2026-12-03, **Locked:** v1 excludes accounts, other users, in-app topic settings, push, archive or search, sharing, regional languages, learning from swipes. (Section 2)
- 2026-12-03, **Locked:** Reuters dropped (no public RSS since 2020); the world feed is chosen from BBC World, The Guardian World or Al Jazeera in step 0.8. Indian sources are The Hindu, Indian Express and Livemint. (Spec, Risks)
- 2026-12-03, **Locked:** topics are India, world, business, economy, sports, tech, science; never celebrity, crime or astrology. Sports is cricket and football only, at most 2 cards, results and major news only. (Section 2)
- 2026-12-03, **Locked:** PWA installed on iPhone, to ship faster and focus on the pipeline; a standalone app only if usage grows. Supersedes the unconfirmed Expo recommendation. (Section 5)
- 2026-12-03, **Locked:** pipeline at 5 AM IST, edition at 7 AM IST. (Section 2)
- 2026-12-03, **Locked:** saved items stay on the phone until cleared. (Section 2)
- 2026-12-03, **Locked:** full article text for kept stories only, RSS text if paywalled. Supersedes "RSS only, no scraping". (Section 4)
- 2026-12-03, **Locked:** cap of 20 stories per edition. Supersedes the cap of 25. (Section 2)
* 2026-12-04, **Locked:** agents write the code under the playbook loop; you own the scoring rubric, the prompts and the labelled test set. (Section 8, D1)
* 2026-12-04, **Locked:** usage events are logged on the phone with a small stats screen; no server. (Section 3, D3)
- 2026-12-04, **Locked:** agents do nearly all the work end to end with minimal intervention from you; testing whether they can is part of the point. You only approve gates, set money, create accounts and label the test set. Supersedes the 4 Dec D1 line that had you own the rubric and prompts. (Sections 1, 6)
- 2026-12-04, **Locked:** Newspaper runs in parallel with your other projects not on weekends only. Supersedes the 4 Dec D2 line. (Section 7)
* 2026-12-04, **Locked:** model spend caps of $15 a month and $1 a run, with a separate test key; any raise comes to you. (Section 4, D1)
- 2026-12-04, **Locked:** you label about 40 real stories yourself, blind to the model's guesses; a quarter is held out for scoring. (Section 6, step 0.10)
* 2026-12-04, **Locked:** brief approved (Gate A), including the 21-day bars and your prediction read as 18 of 21 mornings finished. Next: the PRD. (Whole page)
- 2026-12-06, **Locked:** PRD v1 approved (Gate B, part 1), with its section 11 defaults: nothing shown before 7 AM; edition window 7:00 AM to 11:59 PM IST; floor of 5; order by score; a phone keeps the version it loaded that day; skip stories under 40 words of source; held-out slice of 10 (5 in, 5 out); export reminder after 7 days. (PRD §11)
- 2026-12-06, **Locked:** selection adds a cap of 6 stories per topic, ties broken by source count then recency, and the draft scoring rubric bands (threshold 6) to be tuned against your labels. (PRD §5.2, §7)
- 2026-12-05, **Locked:** private repo on GitHub Free; jobs run on your Mac mini through mac-runner-kit, as two runners (one for secrets, one for agent CI). (TDD §15)
- 2026-12-07, **Locked:** 🆕 public repo, with every job on GitHub's hosted runners for now; fetched article text is never committed; no workflow runs on comments, mentions or pull\_request\_target. Moving the scheduled job to your Mac is an open follow-up: the kit serves private repos only. Supersedes the 2026-12-05 line. (TDD §6, §15)
- 2026-12-07, **Locked:** 🆕 strong model evals. You label about 120 stories blind, with about 60 held out. Each held-out story is scored 3 times. Every summary gets a code fact-check plus a judge model, which is first checked against your 20 grades. Haiku and Sonnet are compared per step, and the cheapest that meets every bar wins. Any prompt or model change needs a passing eval. Supersedes the PRD's held-out slice of 10 and its 20-summary spot-check. (TDD §12)
- 2026-12-08, **Locked:** 🆕 the tech design is approved (Gate B, part 2), including its section 15 Locked lines, the secrets, hosts and accounts in section 13, and the PRD amendments it carries (the run-missing check at 6:11, and the model evals). This is conditional on the feed spike. (TDD)

## From the tech design (section 15), approved 8 Dec 2026

- Locked: 🆕 private repo on GitHub Free; jobs run on your Mac mini through mac-runner-kit as two runners (newspaper-prod holds secrets; newspaper-ci runs agents' code with no model key); the watchdog runs on GitHub-hosted runners; repo variables switch any job back to ubuntu-latest.
- Locked: 🆕 (7 Dec, supersedes the 5 Dec runner line above) public repo; every job on GitHub's hosted runners; fetched article text never committed; no workflow runs on comments, mentions or pull\_request\_target; the live key in a production environment limited to main; moving the scheduled job to your Mac is an open follow-up.
- Locked: hosting on Cloudflare Pages via Direct Upload from GitHub Actions; every deploy carries every edition; the default `pages.dev` address.
- Locked: the job writes only to an orphan `data` branch; `main` changes only by reviewed pull request.
- Locked: Claude Haiku 5.5 for all model steps; no request over 80K input tokens; score in batches of about 15.
- Locked: the meter reserves worst-case cost and stops a run at $1 and the month at $15; Console limits $10 prod and $5 dev.
- Locked: agents can't change workflow files or acceptance tests without you; only `daily.yml` reads the live key.
- Locked: alerts are GitHub failure emails; you re-enable the scheduled workflows so they reach you; run-missing check at 6:11.
- Locked: the app is Preact, Vite and Workbox; the service worker caches the shell only; IndexedDB holds editions, saves and events.
- Locked: secrets, the access rule and hosts as listed in section 13.

## After approval

- 2026-12-08, **Locked:** feed list in config/sources.yaml after the source spike (run 48014168788). Indian Express dropped for v1 (403 to GitHub's IPs; can return via a Mac-side fetch later); BBC World is the world feed; ESPNcricinfo and Nature dropped. Supersedes the 2026-12-03 source line.
- 2026-12-08, **Locked:** 🆕 gate list in docs/gates.md (Gate C, with the 4 Dec caps): only Kirushanth approves, by his own message or a card choice; asks come as one decision card with one recommendation, batched; every merge stays his until he says otherwise, batched into one sitting; agents never apply `ready`. (docs/gates.md)
- 2026-12-08, **Locked:** 🆕 issue list in docs/issues.md (41 issues, waves 1 to 4), with per-issue caps of 3 fix rounds and $2 of test-key spend; a continuing story's new fact is named in scoring; v1 prompts may merge before evals exist, and daily.yml stays off for real editions until E4 passes. Supersedes nothing. (docs/issues.md)
- 2026-12-08, **Locked:** 🆕 the aim is low-risk auto-merge. It switches on only after M1 to M5 (risk rule, enforcer, digest, rehearsed rollback, reviewer check) have merged, 7 days of digests have reached Kirushanth, 3 PRs have passed the full loop, and he picks it on a card; it goes off at launch. Until then every merge stays his. When switched on, this supersedes the merge part of the gate-list line above. (docs/issues.md, docs/gates.md)
- 2026-12-08, **Locked:** 🆕 the guard (`.github/workflows/guard.yml`) alone may use `pull_request_target`: it runs main's copy of the workflow and `ops/` scripts, never checks out or runs pull request code, and uses no secrets. Every other workflow still never uses it. Supersedes the `pull_request_target` part of the 2026-12-07 public-repo line, for this one workflow. (Kirushanth's card, 8 Dec; issue H3)
- 2026-12-08, **Locked:** 🆕 no workflow uses `pull_request_target`. The guard runs on `workflow_run` after a no-permission `guard-trigger.yml`, from main's copy, and reports a commit status `guard`. Supersedes the 2026-12-08 line letting `guard.yml` use `pull_request_target` (GitHub blocks it in public repos by default since 2 Dec 2026, and his event policy did not lift it). (the alternative on his 8 Dec card; guard rebuild)
- 2026-12-08, **Locked:** 🆕 secret scanning, push protection, private vulnerability reporting and Dependabot alerts stay on for this repo (gate G13). He turned them on 8 Dec; private vulnerability reporting confirmed through the API, the other three on his word. Any public repo's setup checklist includes them. (his message, 8 Dec)
- 2026-12-08, **Locked:** 🆕 agents apply the `ready` label themselves to issues from the approved list once their dependencies have merged; new or changed issues still need Kirushanth's OK. Supersedes the `ready` part of the gate-list line. (Kirushanth's card, 8 Dec; docs/gates.md G2)
- 2026-12-08, **Locked:** 🆕 M2's merger merges through a dedicated GitHub App (ID 6123960) on the `main` ruleset bypass list (pull requests only). Its key is the secret `MERGER_APP_KEY` in the `merger` environment (main only), read only by `merger.yml`'s merge job. Auto-merge stays off until `config/automerge.yaml` says `enabled: true`, by his card. (Kirushanth's card, 8 Dec; issue M2)
- 2026-12-09, **Locked:** 🆕 low-risk PRs (main's `ops/risk.py`) are merged by the merger app once green CI, a fresh-context reviewer's pass, main's guard and risk rule, and up-to-date checks all hold; high-risk PRs stay his, batched once a day in the 7 AM digest. Auto-merge switches on after 3 PRs pass the guard cleanly and the M4 rollback is rehearsed live (not after 7 days), by a one-line `config/automerge.yaml` PR. Supersedes the merge part of the 2026-12-08 gate-list line and the switch-on terms of the 2026-12-08 auto-merge aim line. (Kirushanth, 9 Dec: "yes. proceed")
- 2026-12-09, **Locked:** 🆕 `docs/known-limits.md` alone is exempt from the risk rule's high-risk `docs/` folder (exact path only), because every builder PR adds a note there under the definition of done, which kept every PR high risk and auto-merge from ever firing. Other `docs/` paths stay high. (Kirushanth's card, 9 Dec)
- 2026-12-09, **Locked:** 🆕 criteria 14 (Before 7 AM) and 16 (offline) move from A1b to A1a, because A1a's loading code passes their tests unchanged; A1b keeps 15, 29 and 34. (Kirushanth's card, 9 Dec; PR 80)
- 2026-12-09, **Locked:** 🆕 criterion 18 (reopen on the last card seen today) moves from A2 to A1a, because criterion 26 (same card after a version change) needs the same resume code, so 18 passes with A1a; A2 keeps 11, 12, 13 and 33. (Kirushanth's card, 10 Dec; PR 80)
- 2026-12-09, **Locked:** 🆕 three app spec readings. (1) PRD criterion 31: the install hint shows on every open in a Safari tab until dismissed, then never again. (2) PRD §8.1 gains `storage_persist` {granted}, logged once on first run with the `navigator.storage.persist()` answer (TDD §5; issue A4). (3) Criterion 21 is tested end to end (`stats.spec.ts` seeds the shared fixture), not as a unit test, because `computeStats` already exists from H6. (Kirushanth's card, 9 Dec)
- 2026-12-10, **Locked:** 🆕 a kept story with fewer than 60 words of source text (`Body.text`) is "thin" for P6: its card gets no "why it matters" line (`why` null), whatever the model writes. The 40-word thin check (P5) is unchanged. (Kirushanth's card, 10 Dec; PR 95)
- 2026-12-10, **Locked:** 🆕 edition links may be on the feed's own host or on article hosts listed per feed under `hosts` in `config/sources.yaml` (exact host match); BBC and Ars Technica list their article hosts. Supersedes the feed-host-only reading of TDD's 'on a host in config/sources.yaml'. (Kirushanth's card, 10 Dec; PR 97)
- 2026-12-10, **Locked:** 🆕 a same-day 6:07 retry or `--rerun` may send the same source-down or thin alert a second time; it is logged as a known limit, not prevented. (Kirushanth's card, 10 Dec; PR 99)
- 2026-12-10, **Locked:** 🆕 the watchdog's logic lives in `pipeline/watchdog.py`; `ops/watchdog.py` is a 3-line entry point for `python -m ops.watchdog`. (Kirushanth's card, 10 Dec; PR 99)
- 2026-12-10, **Locked:** 🆕 deploy: workflows call `python -m pipeline.deploy` (no ops/deploy.sh); wrangler runs as a pinned `npx wrangler@<version>`, with no lockfile dependency. (Kirushanth's card, 10 Dec; PR 101)
- 2026-12-10, **Locked:** 🆕 deploy refuses the whole upload (exit 3, nothing uploaded) when the newest version of any date's edition is invalid; it never skips a date or serves an older version. (Kirushanth's card, 10 Dec; PR 101)
