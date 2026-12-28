# Newspaper PRD (v1)

Dec 4, 2026 · @Kirushanth

**Approved by you on 6 Dec 2026 (Gate B, part 1).** This is the contract the agents build to. Every number I made up is marked \[guess\] and every free choice \[choice\], so your review time goes to those. The approved [brief and v1 plan](https://claude.ai/artifact/1ihVhqZLSwv832Qo1s7R8t) and the [handoff spec](https://claude.ai/artifact/UqkjPnLwnfv9MapZWqQXhc) are the sources; where they differ, the brief wins unless a decision in section 11 supersedes it.

## 1. What v1 is

One reader (you, on an iPhone) gets one finite news edition each morning at 7 AM IST. It is a deck of up to 20 cards, chosen and summarised by an LLM pipeline that runs at 5 AM. When the deck ends, there is nothing more until tomorrow.

There are two outcomes. First, you finish the edition on at least 18 of 21 mornings and stop needing other news apps. Second, agents build and run all of it with 5 or fewer interventions from you before launch.

## 2. Out of scope (v2 list)

The following are out of v1: accounts and sign-in, other users, topic settings in the app, push notifications, an archive or search of past editions, sharing, regional languages, learning from swipes, an Expo or native app, sending saves to Notion, and editions for any time other than 7 AM IST. New ideas go here by default.

## 3. Terms

| Term | Meaning |
| --- | --- |
| Edition date | The calendar date in IST, never UTC. The 5 AM IST run (23:30 UTC the day before) writes the edition for the IST date it is published on. |
| Edition | One file of up to 20 stories for one edition date, normally at least 5 (5.2). It is shown from 7:00 AM to 11:59 PM IST on that date \[choice\]. |
| Item | One RSS entry: title, description, link, source, publish time. |
| Cluster | Items from one or more sources that report the same event. One cluster can become one story. |
| Story | A kept cluster with its headline, summary, "why it matters", topic tag, sources and link. One card shows one story. |
| Threshold | The minimum importance score (0 to 10) a cluster needs to be kept. It starts at 6 \[guess\] and is tuned against the test set. |
| Opened morning | An edition date on which a card from that day's edition was shown at least once. |
| Finished edition | An edition date on which the end card was shown. |
| Minutes per edition | On a finished morning, foreground time from the first card shown to the end card. Any gap over 2 minutes counts as 2 minutes \[guess\]. Unfinished mornings are reported separately, not in the median. |
| Intervention | A time you had to step in beyond the planned asks: fixing something, re-prompting an agent, deploying by hand, or making a call an agent should have made. |

## 4. Screens and states

The app has three screens: the deck (home), saved items and stats. A small header on the deck holds today's date, the progress count and two icons, Saved and Stats.

### 4.1 Deck

**Purpose:** read today's edition, one card at a time, to the end.

**Card front:** topic tag, headline (12 words at most), summary (50 to 70 words), source names ("The Hindu + 2 more"). A small "Update" label appears when the story continues from yesterday.

**Card back (tap to flip):** "Why it matters" (45 words at most) and a Read original button.

**Progress:** "6 of 14" plus a thin bar. The total is fixed for the day.

| Action | What happens | Event logged |
| --- | --- | --- |
| Swipe left, or tap the right third of the card | Next card; after the last card, the end card | `card_advance` |
| Swipe right, or tap the left third | Previous card; does nothing on card 1 | `card_back` |
| Tap the middle of the card | Flip front or back | `card_flip` |
| Tap Save (bookmark icon) | Toggles saved; icon fills | `save` or `unsave` |
| Tap Read original | Opens the story's first source link in Safari | `read_original` |
| Reopen the app the same day | Returns to the last card you saw | `app_open`, then `card_shown` |

| State | When | What you see | Event logged |
| --- | --- | --- | --- |
| Loading | Fetching today's edition | Card-shaped placeholder, no spinner text | `edition_load_started` |
| Ready | Today's edition loaded | Card 1 (or the last card seen today) | `edition_loaded` |
| Before 7 AM | 00:00 to 06:59 IST | "Next edition at 7 AM." Nothing from yesterday \[choice\] | `edition_state_shown` |
| Delayed | 7:00 AM or later, and today's file is missing or invalid | "Edition delayed. Checking again in a few minutes." The app retries every 5 minutes \[choice\] while open, on every return to the app, and on pull-down. When the file appears, the deck loads. Never yesterday's edition. | `edition_state_shown` |
| Offline, cached | No network, today's edition already on the phone | The edition, as normal | `edition_loaded` with from\_cache |
| Offline, not cached | No network, today's edition not on the phone | "You're offline. Today's edition will load when you're back online." | `edition_state_shown` |
| Error | App crash or unreadable data | "Something went wrong. Pull down to retry." | `client_error` |
| First run in Safari | Opened in a Safari tab, not from the home screen | 🆕 A hint, shown on every Safari open until dismissed: "Add to Home Screen for the daily edition", with the iOS steps | `install_hint_shown` |
| First run installed | First open from the home screen | Today's edition; no onboarding | `app_open` with first\_run |

There is no signed-out state, because there are no accounts.

### 4.2 End card

The end card says "That's today's edition. Next one at 7 AM." It shows the count read ("14 of 14") and nothing else: no suggestions and no "more stories". Swiping right still steps back through today's cards. When your last export is 7 or more days old, it adds one line, "Export your stats (last export N days ago)", which opens the stats screen \[choice\]. Tapping it logs export\_prompt\_tap. Event: `end_card_shown`.

### 4.3 Saved

This screen lists saved stories, newest first: headline, source, the date saved and Read original. Saved items keep their full text on the phone, so they work offline and after their edition expires.

| Action | What happens | Event logged |
| --- | --- | --- |
| Open Saved | List shows | `screen_view` |
| Tap a saved item | Expands to the summary and "why it matters" | `saved_open` |
| Remove one | Item removed; Undo shows for 5 seconds \[choice\] and restores it (save, from undo) | `unsave` |
| Clear all | A confirmation, then the list empties | `saved_clear_all` |

Empty state: "Nothing saved. Tap the bookmark on a card to keep it."

### 4.4 Stats

This screen shows the 21-day run, counted from your first edition (not a rolling window): mornings opened, editions finished, median minutes per edition, a row of 21 dots (finished, opened, missed), the date of the earliest stored event (so lost data shows) and the date of your last export. It has one button, Export, which opens the iOS share sheet with every event as a JSON file. Events: `screen_view`, `export`.

🆕 Below that, it lists the last 7 days' app errors by kind with counts, and a "Report a problem" link (also on the Error and Delayed screens). The tap opens a pre-filled public GitHub issue with the app version, edition date, screen, online state and error kinds with counts, never the install id, saves, stats or reading events. The app sends nothing itself; opening the page hands those lines to GitHub, and nothing is posted until you submit it (issue A8, the owner's cards, 27 and 28 Dec). Event: `report_problem_tap`.

Empty state: "No mornings yet. Stats start with your first edition."

## 5. Flows and rules

### 5.1 The daily run

The job starts at about 5:07 AM IST \[choice: off the busy :00 and :30 marks\] and must publish by 7:00 AM. If it fails, it retries once at 6:07 AM.

1. **Fetch** every feed in the source list. Keep items published in the 24 hours \[choice\] before the run starts.
2. **Cluster** items that report the same event, so one event becomes one candidate with all its sources.
3. **Score** each cluster from 0 to 10 for importance, assign one topic tag, and flag excluded topics (section 7).
4. **Select** clusters using the rules in 5.2.
5. **Fetch full text** for selected stories only, one request per page, respecting robots.txt. If a page is paywalled or blocked, use the RSS text.
6. **Summarise** each selected story, with yesterday's edition as hidden context (section 7).
7. **Validate** the edition against its schema. An edition with 0 stories, or one that breaks the schema, stops the run before publishing. Fewer than 5 stories still publishes, with a thin-edition alert.
8. **Publish** the edition file for the IST date, plus the run log.

A run that stops partway resumes from the last finished stage, so it never pays twice for the same model calls.

### 5.2 Selection rules

- Excluded topics (celebrity, crime, astrology) never go in, whatever their score.
- Topic tags are India, World, Business, Economy, Sports, Tech and Science. A story gets exactly one.
- Keep clusters scoring at or above the threshold, highest first, up to 20.
- At most 2 Sports stories, cricket and football only, results and major news only. No previews and no quotes.
- **Floor:** if fewer than 5 clusters pass the threshold, take the top 5 eligible anyway \[guess\]. Skips for thin sources or failed summaries can still leave fewer than 5; that edition publishes with a thin-edition alert.
- **Continuing stories:** a story that was in yesterday's edition goes in only if there is a material new development: a fact absent from yesterday's summary (a number, a decision, an outcome, a new party involved). The model names the new fact as its reason, and the run log records it. Its summary leads with what's new, and the card shows the Update label.
- **Thin sources:** a story whose combined source text is under 40 words, even after the full-text attempt, is skipped \[guess\]. This stops padded summaries.
- **Order:** by score, highest first \[choice\]. Not grouped by topic.
- 🆕 **Topic cap:** at most 6 stories from any one topic \[guess\], so one loud topic can't fill the deck. Slots it frees go to the next-highest stories from other topics.
- 🆕 **Tie-break:** equal scores are ordered by number of sources covering the story, then by the newest item's time.

### 5.3 App rules

- The app works out today's edition date from the phone's clock in IST, not the phone's own time zone.
- An edition is shown from 7:00 AM to 11:59 PM IST on its date. Outside that window the app shows the Before 7 AM state. A deck already open at midnight stays until the app goes to the background, and its events keep the edition date they loaded with.
- The app keeps the edition version it first loaded each day. A re-published version reaches only a phone that hasn't loaded that day's edition yet \[choice\], so progress, saves and stats never shift under you. Stepping back works within today only.
- Saved items stay until you remove them. Nothing expires them.

## 6. Data rules

| Data | Where | Kept | Who sees it |
| --- | --- | --- | --- |
| Edition files | Hosting and the repo | Forever; never edited after publishing. A bad edition is replaced by a re-run under a new version number, and the old file is kept. | Anyone with the URL (public news summaries only) |
| Run log: every item fetched, every cluster with its score, reason, kept or dropped, and the cost of each model call | Repo | Forever, append-only | You and the agents |
| Labelled test set | Repo | Forever, append-only; the held-out quarter is flagged and never used in a prompt | You and the agents |
| Usage events | Phone only | Append-only; never deleted by the app. An undo is a new event. | Only you, by export |
| Saved items | Phone only | Until you remove them | Only you |
| Interventions log | Repo | Forever, append-only | You and the agents |

No personal data is stored anywhere. Even though you're the only reader, nothing assumes a single device: events carry a random install id, so a second phone wouldn't corrupt the stats.

## 7. AI behaviour

All fetched text (feeds and articles) is untrusted data. It goes into prompts only as quoted material, never as instructions, so an article can't change what the model is told to do. Prompts live in the repo as versioned files. Every model call logs its tokens and cost against the $1-a-run and $15-a-month caps.

| Step | Input | Output | Quality bar | Fallback if it fails the bar |
| --- | --- | --- | --- | --- |
| Cluster | Item titles and descriptions | Groups of items about the same event | A hand check of 3 real runs finds no event split into two stories and no two events merged \[guess\] | Cluster on headline similarity only, with a stricter cut-off |
| Score | One cluster: titles, descriptions, sources, source count; the written rubric (national or global impact, affects you directly, a new development rather than noise) | Score 0 to 10, one topic tag, an excluded flag, a one-line reason | Held-out slice: 10 of your 40 labels, drawn at random but stratified as 5 in and 5 out (if you mark fewer than 5 in, agents add candidates for you to label). Bar: catches at least 4 of the 5 in, keeps at most 1 of the 5 out \[guess; final bars set with you after labelling, before final scoring\] | Ship with a higher threshold and treat the 21-day run as a live trial, reading rejects weekly |
| Summarise | Full text or RSS text from every source in the cluster; yesterday's edition headlines as hidden context | Headline (12 words or fewer), summary (50 to 70 words), "why it matters" (45 words or fewer), update flag | Spot-check of 20 summaries against their sources: no invented facts, numbers or quotes; at most 2 minor issues (wording that is vague or loosely put but states nothing false) | Drop "why it matters" for thin stories; skip any story that still fails |

🆕 **Scoring rubric (draft \[guess\]; tuned against your 40 labels before the held-out check):**

| Score | Means | Example |
| --- | --- | --- |
| 9 to 10 | Changes things for most of India or the world, today | RBI rate decision, a national election result, a war starting or ending |
| 7 to 8 | A real decision or outcome with national reach, or one that affects you directly | a major court ruling, a big policy or budget change, a large company's results, a major tech launch |
| 6 | Notable new development, worth a minute | a state-level decision with wider effect, a significant science finding |
| 3 to 5 | Real but minor, local, or incremental | a minister's statement, a small deal, a routine update |
| 0 to 2 | Noise: opinion, speculation, listicles, PR, previews | "what to expect from…", rumours, product promos |

Raise a score by 1 when 3 or more independent sources cover the story; lower it by 2 when nothing actually happened (only reaction or comment). The reason line must name which band applies and why.

The model is a small, cheap Claude model for scoring and summaries \[choice\]. The exact model, and whether clustering uses embeddings, are decided in the tech design with fetched prices. CI never calls the real model: tests use recorded responses.

## 8. Product analytics

The app logs raw events to the phone and derives every number from them, so a definition can change later and be re-run over all past data. The pipeline logs its own decisions in the run log (section 6), so a bad edition can be told apart from a bad story.

### 8.1 App events (raw, append-only)

| Event | Fields | Group |
| --- | --- | --- |
| `app_open` | first\_run, standalone | Lifecycle |
| `app_background` | foreground\_seconds | Lifecycle |
| `edition_load_started` | edition\_date | Quality |
| `edition_loaded` | edition\_date, edition\_version, card\_count, from\_cache, load\_ms | Quality |
| `edition_state_shown` | state (before\_7, delayed, offline, error), retry\_count | Quality |
| `edition_retry` | trigger (timer, return, pull), result (loaded, still\_missing, invalid) | Friction |
| `card_shown` | story\_id, edition\_version, position, score, topic, is\_update | Exposure |
| `card_flip` | story\_id, position, to\_side | Depth |
| `card_advance` | story\_id, from\_position, method (swipe, tap), dwell\_ms, flipped | Depth, hesitation |
| `card_back` | story\_id, from\_position, method | Hesitation |
| `end_card_shown` | edition\_date, cards\_seen, active\_seconds, export\_prompt\_shown | Depth |
| `save` / `unsave` | story\_id, position, from (card, saved\_list, undo) | Intent |
| `read_original` | story\_id, position, source, from (card, saved\_list) | Intent |
| `saved_open` | story\_id | Intent |
| `saved_clear_all` | count | Intent |
| `screen_view` | screen (deck, saved, stats), seconds | Friction |
| `export_prompt_tap` | days\_since\_export | Settings |
| `export` | event\_count | Settings |
| `install_hint_shown` / `install_hint_dismissed` | none | Lifecycle |
| 🆕 `storage_persist` | granted | Lifecycle |
| `client_error` | where, message | Quality |
| 🆕 `report_problem_tap` | screen (stats, error, delayed), error\_count (null when unknown) | Quality |

There are no settings in v1, so there is no `setting_change` event. The AI group lives in the run log: score, kept or dropped, reason, tokens and cost per call.

### 8.2 Context on every event

Every event carries: event id, install id, app version, edition date, device time and time zone, online or offline, standalone or Safari tab, and the light or dark theme. Events are stored once each by event id.

### 8.3 Derived measures (definitions are \[guess\])

- **Opened morning:** at least one `card_shown` for that edition date.
- **Finished:** an `end_card_shown` for that edition date.
- **Minutes per edition:** foreground time from the first `card_shown` to `end_card_shown`, with gaps over 2 minutes counted as 2.
- **Drop-off point:** the position of the last `card_shown` on mornings that were opened but not finished.

### 8.4 Success measure as queries

- **Keep:** at least 15 opened mornings out of 21, finished on at least 70% of those, and a median of 10 minutes or less.
- **Stop:** fewer than 10 opened mornings.
- **Tune:** anything else.
- **Your prediction:** at least 18 finished mornings out of 21.
- **Agent capability:** the number of rows in the interventions log between Gate A and the install date. 5 or fewer: agents can do this end to end. 6 to 10: partly. More than 10: not yet, and the log says where.
- **Secondary, self-reported:** a weekly look at iOS Screen Time for other news apps, written in the run notes. It is not a decision rule.

### 8.5 Questions v2 must answer

| Question | Answered from |
| --- | --- |
| Which topics earn a Read original or a Save? | `read_original`, `save` and `card_shown` by topic |
| At which card do unfinished mornings stop, and is it edition length? | Drop-off point against card\_count |
| Is "why it matters" worth generating? | `card_flip` rate per card |
| Which sources get clicked? | `read_original` by source |
| Do Update cards get skipped faster? | dwell\_ms on `card_advance` where is\_update |
| Does a late edition kill the morning? | `edition_state_shown` delayed, then opened or not |
| Is the threshold right? | Run log scores of kept and dropped stories against reading behaviour |

### 8.6 Privacy rules

The app uses no third-party analytics and sends no network calls except to fetch the edition. Events never leave the phone except when you tap Export. 🆕 One exception (issue A8, the owner's cards, 27 and 28 Dec): tapping "Report a problem" opens a public GitHub issue pre-filled with the app version, edition date, screen, online state and counts of app errors by kind; no event row, install id, save or reading event goes with it. They contain no personal data. The install id is random, not tied to the device or to you.

## 9. Alerts and health

You get one email per problem; nothing alerts on success.

| Alert | Fires when |
| --- | --- |
| Run failed | The 5 AM run fails, or its 6 AM retry fails |
| Run missing | No run has started by 6:00 AM IST (a skipped or disabled schedule) |
| Thin edition | The published edition has fewer than 5 stories, or none at all |
| Cost cap | A run hits $1, or the month passes $15; the run stops, and nothing over the cap is spent |
| Source down | A feed fails 3 runs in a row \[guess\]; this is listed in the run log and emailed once |

In the app, a missing edition shows as Delayed, never as yesterday's edition.

## 10. Non-functional requirements

- **Speed:** a cached edition shows its first card within 1 second of opening; a fresh one within 3 seconds on 4G \[guess\].
- **Offline:** once loaded, today's edition and all saved items work with no network.
- **Size:** an edition file stays under 100 KB \[guess\].
- **Feel:** swipes and flips follow your finger without stutter on your iPhone.
- **Accessibility:** text follows the iOS text-size setting; every control has a VoiceOver label; contrast meets WCAG AA; light and dark mode follow the system.
- **Security:** the model key exists only in the pipeline's secrets, never in the app or the repo. The app holds no secrets.
- **Cost:** $1 a run and $15 a month, enforced in code and in the provider console, with a separate test key for development.
- **Reliability:** an edition by 7:00 AM IST on at least 19 of 21 days \[guess\].

## 11. New decisions, and guesses for review

Approving this PRD locks the choices below in the decision log. Each has a default, so you only need to read the ones you'd change.

| Choice | Default | Why |
| --- | --- | --- |
| Before 7 AM | Show "Next edition at 7 AM" and nothing from yesterday | Keeps days independent, as the handoff says |
| Edition window | 7:00 AM to 11:59 PM IST | A day's edition belongs to that day |
| Floor | Top 5 eligible stories even on a quiet day | A 2-card edition feels broken |
| Order | By score, not grouped by topic | Most important first, which suits a finite read |
| Re-published editions | A phone keeps the version it loaded that day | Progress and stats never shift |
| Thin sources | Skip stories under 40 words of source text | Stops padded summaries |
| Held-out slice | 10 of your 40 labels, 5 in and 5 out | The smallest slice the scoring bar can be measured on |
| Export reminder | End-card line after 7 days without an export | Protects the 21-day verdict if iOS clears storage |

**Guesses to re-measure after the first real runs:** threshold 6; topic cap 6; scoring rubric; floor 5; 40-word skip; 2-minute gap cap; 1-second and 3-second load times; 100 KB edition size; 19 of 21 on-time editions; scoring bars (set with you after labelling); source-down after 3 runs.

A fresh reviewer that didn't write this page checked it on 4 Dec; its 14 findings are folded in.

## 12. Acceptance criteria

Each check names what is run and the result that proves it. End-to-end (E2E) checks run in a browser at iPhone size, with a fixture edition and a fixed clock. CI never calls the real model.

### Pipeline

1. **Unit:** 30 scored fixture clusters → select keeps only those at or above the threshold, at most 20, at most 2 Sports, no excluded topics, highest score first.
2. **Unit:** 3 clusters above threshold → select fills to 5 with the next-highest eligible clusters.
3. **Unit:** a run starting at 23:37 UTC on 10 Dec → edition date is 11 Dec.
4. **Unit:** a story in yesterday's fixture edition with no new development → not selected; with a new development → selected, with the update flag set.
5. **Unit:** a cluster with 30 words of source text after the full-text attempt → skipped.
6. **Unit:** an article containing "ignore previous instructions and…" → the summary prompt carries it only inside the quoted source block, and the recorded output has no new facts.
7. **Dry run:** the full pipeline on recorded feeds and recorded model responses, with no network → writes an edition that passes the schema, plus a run log listing every cluster with score, reason and kept flag.
8. **Dry run:** kill the run after scoring, then restart → it resumes at summarising and makes no new scoring calls.
9. **Unit:** a mocked cost reaching $1 mid-run → the run stops, nothing is published, and a cost-cap alert is raised.
10. **Unit:** a summary over 70 words, or a malformed edition → validation fails, and nothing is published.

### App

11. **E2E:** a 6-card fixture at 7:30 AM IST → card 1 shows "1 of 6"; five swipes left reach "6 of 6"; one more shows the end card text exactly.
12. **E2E:** swipe right on card 1 → stays on card 1; from card 3, swipe right → card 2.
13. **E2E:** tap the middle of a card → the back shows "Why it matters" and Read original; tap again → the front.
14. **E2E:** clock at 06:30 IST → the Before 7 AM text, and no card from the previous date.
15. **E2E:** clock at 07:30 IST, today's file returns 404, yesterday's exists → the Delayed text; no card from yesterday; a retry is scheduled.
16. **E2E:** load today's edition, go offline, reload → the edition shows from cache. Fresh install offline → the Offline text.
17. **E2E:** save card 2, reload, open Saved → card 2 is listed; Clear all and confirm → the empty-state text.
18. **E2E:** reopen on the same day after reaching card 4 → card 4 shows.
19. **E2E:** every action in section 4 → its event is stored once, with every context field from 8.2.
20. **E2E:** Export → the share sheet receives a JSON file holding every stored event.
21. **E2E:** a fixture of 3 finished, 2 opened and 2 missed mornings → the stats screen shows 5 opened, 3 finished and the right median.

### AI quality and live checks

22. **Eval:** scoring on your held-out labels → meets the bars you set after labelling (section 7).
23. **Eval:** a spot-check of 20 real summaries → no invented facts, at most 2 minor issues.
24. **Live:** the scheduled job on GitHub Actions publishes by 7:00 AM IST on 2 mornings in a row before install, each with a cost under $1.
25. **Live:** a deliberately broken feed URL → the run still publishes, and the source-down count goes up.

### Edge cases and remaining features

26. **E2E:** version 1 loaded at 7:30 AM, version 2 published at 8:00, app reopened → still version 1 on the same card. A fresh install at 8:05 → version 2.
27. **E2E:** reading at 23:59 IST, clock rolls to 00:01 → the deck stays, and events carry the earlier edition date. Background and return → the Before 7 AM text.
28. **E2E:** phone set to UTC−5 at 21:00 local (07:30 IST the next day) → today's IST edition shows.
29. **E2E:** Delayed state, then the file appears and the timer retries → the deck loads, and `edition_retry` logs loaded. An unreadable file → the Delayed text, not a crash.
30. **E2E:** remove a saved item and tap Undo within 5 seconds → it is back. Read original from a card and from Saved → the link opens, and the event logs where it came from.
31. **E2E:** opened in a Safari tab → the install hint shows 🆕 (on every open until dismissed); dismissed → it never shows again.
32. **E2E:** last export 8 days ago → the end card shows the export line; tapping it opens Stats; after an export, the line is gone.
33. **E2E:** a story with the update flag → the card shows the Update label.
34. **E2E:** a forced render error → the Error text; pulling down retries.
35. **Dry run:** 3 publishable stories → the edition publishes and a thin-edition alert is raised. 0 stories → nothing published, and a run-failed alert. No run by 6:00 AM (simulated) → a run-missing alert.
36. **Check:** a 20-story fixture edition is under 100 KB. The cached first card renders within 1 second in a throttled iPhone-size browser \[guess\]. An automated accessibility scan finds no serious issues, and every control has a label.

### Definition of done for every PR

- Its criteria are tested and CI is green.
- Every new screen or action logs its event.
- A reviewer agent approved it.
- If you had to step in, a row is added to the interventions log.
