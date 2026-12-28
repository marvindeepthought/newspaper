# Interventions log

Every time Kirushanth had to step in beyond the planned asks (a fix, a re-prompt, a manual deploy, a decision an agent should have made). Append-only; one row each. Bar: 5 or fewer between Gate A and install (PRD 8.4).

| Date | What happened | Why an agent couldn't | Stage |
| --- | --- | --- | --- |
| 2026-12-08 | Created the GitHub repo and granted the Claude app access to it | the agent session can't create repositories | setup (planned ask, not counted) |
| 2026-12-08 | Added the four feed hosts (www.thehindu.com, www.livemint.com, feeds.bbci.co.uk, feeds.arstechnica.com) to the cloud environment's network allowlist in settings, so agents could build the labelling batch | the cloud container blocked the feeds, and the service rejected the agent's create_environment and update_environment calls | 7 eval set (unplanned, counted: 1) |
| 2026-12-08 | Opened the failed guard run and pasted its error: GitHub now blocks `pull_request_target` in public repos without an event policy | the agent's API access can't read startup errors, and docs.github.com was unreachable from its session; the agent had not checked for the 2 Dec policy change before switching triggers | 12 first PR (unplanned, counted: 2) |
| 2026-12-08 | Added an Actions event policy for `pull_request_target`, then pasted the same startup error again when it did not help; the guard was rebuilt on `workflow_run` instead | agents can't change repo Actions settings (403) or read the policy docs; the agent's first design depended on a trigger GitHub had restricted | 12 first PR (unplanned, counted: 3) |
| 2026-12-08 | Created the merger GitHub App, installed it, stored its key in the `merger` environment, and added it to the `main` ruleset bypass list | creating apps, environments, secrets and ruleset entries needs his login (G7, G11) | M2 (planned ask, not counted) |
| 2026-12-11 | Started `dev-run` for R1 and downloaded and attached its dev-recordings zip | agents get 403 on workflow dispatch and can't reach the artifact download host (his card, 11 Dec) | R1 (planned ask, not counted) |
| 2026-12-11 | Started `dev-run` a second time and attached the new zip, after the first set was refused because 5 held-out test stories were still in that day's feeds | R1's recorder didn't filter held-out stories from the feeds; the agent hadn't foreseen the overlap between the labelled days and the recording day | R1 (unplanned, counted: 4) |
| 2026-12-28 | Reported that the "Report a problem" link wasn't on his phone, then followed steps to close and reopen the app twice | the service worker never took over on a new version, and no test covered an update; found only on his phone | A9 (unplanned, after launch; the bar of 5 was for before live) |
