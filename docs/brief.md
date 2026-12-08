# Newspaper brief and v1 plan

Dec 4, 2026 · @Kirushanth

**Approved by you on 4 Dec 2026 (Gate A).** The PRD (the detailed spec) is next, as the playbook orders it.

**Verdict:** the product is settled, and as of 4 Dec so is the shape of the build: agents do nearly all of it end to end, in parallel with your other projects, and you step in only where a person must (approvals, money, accounts, labelling). That makes this a test of the agents as much as of the app, so the brief now measures both.

Sources: [existing spec](https://claude.ai/artifact/UqkjPnLwnfv9MapZWqQXhc), context.md, your answers of 3 Dec, and the pre-dev playbook (stages 1 and 2).

## 1. Problem and goal

**Goal:** each morning you know what matters in India and the world in under 10 minutes, and then you stop.

- **Problem:** morning news arrives as an endless feed. You scroll past what matters into what doesn't, and nothing tells you that you're done.
- **Learning goal:** learn app development end to end (original context), with most of the learning in the LLM pipeline: ingest, cluster, score, summarise, evaluate. That weighting is your 3 Dec reason for choosing a PWA.
- **Tried before, and why it failed:** v2 of your AI news bot, but nothing on file says why v1 stopped working for you. The playbook asks for this because it kills solutions that repeat the failure. Not blocking; see section 8.

**Second goal (agent capability):** find out whether agents can build and run an app end to end with minimal intervention from you. Your involvement is limited to the gates, money, accounts and the test-set labels.

## 2. User and scope

**User:** you alone, on an iPhone, using a web app installed to the home screen.

**v1 is:**

- A pipeline that runs at 5 AM IST and writes one edition file by 7 AM IST.
- Topics: India, world, business, economy, sports, tech, science. Never celebrity, crime or astrology.
- Sports: cricket and football only, at most 2 cards, results and major news only, no previews or quotes.
- Up to 20 cards a day; only stories above the importance threshold go in, so a quiet day is shorter.
- Full article text is fetched for kept stories only; if it is paywalled, the RSS text is used.
- The deck: card front and back, swipe or tap to advance, step back within today, "6 of N" progress, the end card.
- Save and Read original. Saved items stay on the phone until you clear them.
- "Edition delayed" when today's file is missing; never yesterday's edition.

**Out of v1 (the v2 list):** accounts, other users, topic settings in the app, push notifications, archive or search, sharing, regional languages, learning from swipes, an Expo or native app, sending saves to Notion. New ideas go on this list by default.

## 3. Success measure and experiment rules

**Measure:** mornings opened, editions finished (reached the end card) and minutes per edition, read from the app's own event log (kept on the phone, decided 4 Dec). The numbers below are my proposal; you set them before launch, because rules written after the data arrive get bent to fit it.

**The run:** 21 days, starting the first morning the app is live on your phone.

| Result after 21 days | Then |
| --- | --- |
| Opened on 15 or more mornings, finished 70% or more of those, median 10 minutes or less | Keep it as your morning news. |
| Opened on fewer than 10 mornings | Stop work. Write one paragraph on why, and archive it. |
| Anything else (for example 10 to 14 mornings, under 70% finished, or a median over 10 minutes) | One week of tuning (threshold, edition size, summary length), then one re-check against the same bars. |

**"Stopped opening other news apps"** cannot be read from this app's data. My recommendation: check iOS Screen Time once a week and record it as a self-reported, secondary measure, not a decision rule.

**Agent capability measure:** agents log every time you had to step in beyond the planned asks (a fix, a re-prompt, a manual deploy, a decision they should have made) in an interventions file in the repo. From brief approval to the app live on your phone: 5 or fewer interventions means agents can do this end to end; more than 10 means they can't yet, and the log says where \[guess bars\].

**Your prediction:** in your words (4 Dec), "gather my daily news through this app and complete the feeds on a daily basis." As a number the stats screen can check: you finish the edition on at least 18 of 21 mornings and get your news from no other app \[accepted with the brief, 4 Dec\].

## 4. Guardrails

- **Quality:** every fact on a card comes from its source text. "Why it matters" may explain stakes but may not add facts the sources don't contain; a spot-check of summaries against sources tests this (step 1.1). Excluded topics never appear, and sports never takes more than 2 cards.
- **Fetching:** full text for kept stories only (20 pages a day at most), one request per page, robots.txt respected, no personal details in the user agent. Paywalled pages fall back to RSS text. This replaces "RSS only, no scraping" from the original context.
- **Security:** fetched article text is treated as untrusted data, so text inside an article can't redirect the model's instructions. The scheduled job gets the narrowest GitHub permissions it needs, and the model key lives only in GitHub secrets.
- **Privacy:** no accounts and no personal data anywhere. Saves and usage events stay on the phone. The edition file holds only public news summaries, so public hosting is fine.
- **Cost:** model calls are the only variable cost. The earlier estimate of under $1 a day is a guess, not measured. Caps (decided 4 Dec): $15 a month and $1 a run, enforced in code and in the provider console, with a separate test key (D1). Prices get fetched and dated in the cost step, and the caps are redone then.
- **Alerts:** you get an email if the 5 AM run fails, never starts by 6 AM, writes an empty edition, or hits a cost cap. The app says "Edition delayed" when today's file is missing.
- **Rollback:** each edition file and each app version is kept, so a bad edition can be swapped for a re-run and a bad app deploy rolled back to the last good one.
- **Backups:** the labelled test set lives in the repo. Usage events get a weekly export from the phone.
- **Reliability:** an edition by 7 AM IST on at least 19 of 21 days \[guess\].

## 5. Stack

**Locked 3 Dec:** a PWA installed to the iPhone home screen; a standalone app comes only if usage grows. **Agreed but not yet locked** (approve with this brief): a Python pipeline on a GitHub Actions schedule, and the edition file on free static hosting.

Three things to verify in the tech design, all unverified today:

- **Hosting.** GitHub Pages from a private repo needs a paid GitHub plan, as far as I know ([GitHub plans](https://docs.github.com/en/get-started/learning-about-github/githubs-plans)). With a private repo on the free plan, Cloudflare Pages can serve both the app and the edition file.
- **Schedule timing.** GitHub's scheduled runs can start late under load, and schedules can be switched off after a long stretch without repo activity ([one report](https://crontap.com/blog/github-actions-cron-drift-problem)). GitHub schedules run in UTC, so 5 AM IST is 23:30 UTC the day before: the edition's date must be set in IST, and the run should avoid the busy :00 and :30 marks.
- **Saved items and events on iOS.** Home-screen web apps should be exempt from Safari's 7-day storage deletion, but there are reports of data being lost ([WebKit bug 237350](https://bugs.webkit.org/show_bug.cgi?id=237350)). You chose phone-only saves; the tech design should say how likely a loss is, and the weekly event export covers the usage data.
- **Network hosts.** The tech design lists every host the pipeline reaches (each feed and article site, the model API, any embeddings provider, the hosting service) for your approval.

Model: a small, cheap model (Claude Haiku class) for scoring and summaries \[choice\]. The exact model, the clustering approach and prices go in the tech design and cost step.

## 6. Phased plan

Agents do every step except the ones marked **You**, which only a person can do. Your approvals are batched into as few sittings as possible. Your total time before the app is live is about 2 hours \[guess\].

| Step | What | Who | Your time | Depends on |
| --- | --- | --- | --- | --- |
| 0.1 | Approve this brief (Gate A) | **You** | 15 min | none |
| 0.2 | PRD: screens and every state (including what shows before 7 AM and when an edition expires), usage events, checkable acceptance criteria | Agent | none | 0.1 |
| 0.3 | Tech design: hosting, pipeline stages, testing, security, alerts, rollback, hosts and secrets, verified limits | Agent | none | 0.2 |
| 0.4 | Cost estimate with fetched prices; caps | Agent | none | 0.3 |
| 0.5 | Gate list, written into the project instructions and the repo | Agent | none | 0.1 |
| 0.6 | Approve PRD, tech design and cost cap in one sitting (Gates B and C) | **You** | 30 min | 0.2 to 0.5 |
| 0.7 | Create the model API key with a spend limit plus a test key, and the hosting account; agents create the repo (Gate D) | **You**, guided step by step | 30 min | 0.6 |
| 0.8 | Repo setup: specs, decision log, CLAUDE.md, agent roles, protected acceptance tests, cost logger, interventions log, CI that never calls the paid API | Agent | none | 0.7 |
| 0.9 | Source check from GitHub Actions: settle the feed list (including cricket, football, tech and science feeds) and test full-text fetch | Agent | none | 0.8 |
| 0.10 | Label about 40 real stories in or out, without seeing the model's guess (D2) | **You** | 30 min | 0.9 |
| 0.11 | Issues filed and marked ready; the gate list sets which merges need you | Agent | none | 0.6 |
| 1.1 | Pipeline, writing raw JSON, scored against the held-out labels; summary spot-check against sources | Agent | none | 0.10, 0.11 |
| 1.2 | Tune the threshold over 2 real mornings against the test set | Agent | none | 1.1 |
| 2.1 | The PWA: deck, end card, delayed state, saves, stats screen, weekly export | Agent | none | 0.11 |
| 3.1 | Install on your iPhone and start the 21-day run | **You** | 5 min | 1.2, 2.1 |
| 3.2 | The 21-day run, then the verdict from section 3 | **You** read it each morning | 10 min a day | 3.1 |

A fresh reviewer that did not write this page checked it on 4 Dec, as the playbook asks; its 12 findings are folded in.

## 7. Calendar

**Live on your phone around 11 Dec, verdict around 1 Jan 2027 \[guess\].** Newspaper runs in parallel with your other projects, so agent work isn't tied to weekends; 11 Dec holds if you clear the first three of your **You** steps.

What sets the timeline: your four steps (about 2 hours in total), the agents' build time (a guess until measured) and the fixed 21-day run.

| When | What | Your part |
| --- | --- | --- |
| 4 to 5 Dec | Brief approved; agents write PRD, tech design, cost estimate | Approve the brief |
| 6 Dec | Specs approved; keys and accounts; repo setup and source check start | One sitting for Gates B and C; create keys (30 min) |
| 7 Dec | Test set ready to label | Label 40 stories (30 min) |
| 7 to 9 Dec | Agents build the pipeline and the PWA in parallel | Merges the gate list reserves for you |
| 9 to 10 Dec | First two real editions; agents tune the threshold | none |
| 11 Dec | App installed on your iPhone; the 21-day run starts | 5 min |
| 1 Jan 2027 | Verdict against section 3 | Read the stats |


## 8. Open decisions

Only three things need your answer now; everything else has a default the agents will use unless you say otherwise.

| # | Needs you because | Ask | Recommendation |
| --- | --- | --- | --- |
| D1 | It spends your money | Model spend caps | Decided 4 Dec: $15 a month and $1 a run, with a separate test key; rechecked after prices are fetched |
| D2 | An agent grading its own scoring isn't a test | Label about 40 real stories yourself (30 min), or let agents label them | Decided 4 Dec: you label them yourself, blind to the model's guesses |
| D3 | Only you know it | Your one-line prediction for the 21 days | none |

**Defaults the agents will use unless you object:** the section 3 bars as drafted; a private repo on GitHub (code and the 5 AM job), with the app and edition file served from Cloudflare Pages; a weekly export of usage events; the feed list settled in the source check. Why the v1 news bot didn't stick would sharpen the PRD, but it isn't blocking.

## 9. Decision log

Newest last. A line is never edited; a new line supersedes it.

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
