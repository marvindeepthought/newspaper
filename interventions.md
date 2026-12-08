# Interventions log

Every time Kirushanth had to step in beyond the planned asks (a fix, a re-prompt, a manual deploy, a decision an agent should have made). Append-only; one row each. Bar: 5 or fewer between Gate A and install (PRD 8.4).

| Date | What happened | Why an agent couldn't | Stage |
| --- | --- | --- | --- |
| 2026-12-08 | Created the GitHub repo and granted the Claude app access to it | the agent session can't create repositories | setup (planned ask, not counted) |
| 2026-12-08 | Added the four feed hosts (www.thehindu.com, www.livemint.com, feeds.bbci.co.uk, feeds.arstechnica.com) to the cloud environment's network allowlist in settings, so agents could build the labelling batch | the cloud container blocked the feeds, and the service rejected the agent's create_environment and update_environment calls | 7 eval set (unplanned, counted: 1) |
