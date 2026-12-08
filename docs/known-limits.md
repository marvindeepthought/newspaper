# Known limits

🆕 Dormant code, known gaps and "revisit when" notes. Each is added in the PR that creates it. H1 extends this file.

## Guard (`.github/workflows/guard.yml`, `ops/guard.py`, `ops/guard_cli.py`), added by H3

- **It stops mistakes, not a determined cheater.** Agents post as the owner's GitHub account, so a label an agent adds looks like his. The rule that agents never add `approved-by-owner` is a convention; his review and merge are the real gate.
- **It runs main's copy.** The workflow uses `pull_request_target`, so the workflow file and the guard scripts come from `main`; nothing from the pull request is checked out or run, and no secrets are used. A change to the guard is judged by the old guard and takes effect only after he merges it. The PR that moves the guard to this trigger gets no `guard` run at all and is merged by his bypass.
- **The label covers a commit.** The commit is read from this workflow's own `labeled` runs (their run-name, built by GitHub). If any protected path differs between that commit and the head, the label comes off and the run fails, however many pushes, closes or reopens came between. If the commit can't be found or read, the label comes off too. A push landing in the seconds between his look and his click would be covered; that window is accepted.
- **Only main's runs are trusted.** A pull request into another branch runs that branch's `guard.yml`, so runs are trusted only when they ran on `main` at a commit on `main`.
- **The guard run sits on main's commit, not the PR head.** With `pull_request_target`, the run's commit is main's tip; the PR's head SHA is only in the run title. The batch list matches guard runs by title, and whether the ruleset's required `guard` check shows as passed on the PR head is checked on the first live run.
- **Fails closed, needs a relabel:** a label given more than 1,000 guard runs ago; a PR labelled before this guard merged (any open PR then needs relabelling); a labelled commit that was force-pushed away.
- **A same-named check can be faked.** A pull request can add a workflow with a job called `guard`. Adding a workflow is itself a protected change, so the real guard fails, but two `guard` checks then show. He reads the guard run's link on the batch list, not the check name. Revisit when M2 reads runs by workflow path.
- **Size cap.** A pull request changing 3,000 or more files, or one whose file list can't be read in full, fails.
- **The live-key check** looks for the key's name, `secrets[`, `toJSON(secrets)` and `secrets: inherit` in every workflow except `daily.yml` and `secrets-check.yml`. A workflow could still reach a secret by other means; his review of `.github/` covers it.
- **`ops/guard_cli.py`** (the API and git glue) has no unit tests; it is exercised by the guard's live runs. Revisit when H2's CI exists.

## Agent loop and schedules, added by H1 🆕

- 🆕 **Agents can't start workflows.** A dispatch from the agents' account gets 403, so every workflow start is the owner's: `dev-run` (evals, recordings), a `daily.yml --rerun`, and any rerun. Until that changes, a bad edition waits on him, and TDD §11's recovery table ("agent" for reruns) is wrong. A workflow can only be dispatched once it is on `main`, so every dispatch check is post-merge. Revisit if the app gains Actions write.
- 🆕 **One `approved-by-owner` label covered later pushes** until H3. Closed by H3's per-commit guard (section above).
- 🆕 **The 60-day schedule pause is unverified for this repo.** In a public repo GitHub pauses a schedule after 60 days without activity. Whether the daily commits to the orphan `data` branch count as activity is a guess; if they don't, `daily.yml` and `watchdog.yml` stop together. Revisit at 50 days after go-live: check the Actions tab, and re-enable (his login) if paused.
- 🆕 **Scheduler-stall blind spot** (TDD §11). The watchdog is a scheduled workflow too. If GitHub's scheduler stalls for hours, neither the daily run nor the watchdog starts, no email comes, and the app just shows Delayed. An outside dead-man service would close it, at the cost of a new account and host (G7). Revisit if it happens once.
- 🆕 **Prompts before evals** (approved 8 Dec). The v1 prompts in P2, P3 and P6 may merge before the eval exists; `daily.yml` is not switched on for real editions until E4 passes.

## Reviewer status (`ops/review_status.py`), added by M5 🆕

- 🆕 **A commit status, not a check run.** The agents' GitHub access is refused every write under check-runs, so the reviewer's verdict is a commit status with context `reviewer`. Revisit if the app gains Checks write.
- 🆕 **A convention, not a gate.** The reviewer posts as the owner's account, like every agent, so any agent could post a passing `reviewer` status. His review and merge are the real gate; M2 must treat the status as a record of the review, not proof of it.
- 🆕 **Pinned to the reviewed commit.** The reviewer passes the SHA it reviewed (`git rev-parse HEAD` in its checkout); the script posts only if that is still the PR head, otherwise it posts nothing and exits 1. A push between that head read and the post (well under a second) is the only window left. A later push leaves the new head with no status.
- 🆕 **Only the last line counts.** A report whose last non-empty line isn't `Verdict: approve` or `Verdict: changes needed (<n> blocking)` with n of 1 or more posts `error`, never success. If the report has a Blocking section, an approve with items listed there, or a count that differs from the number listed, also posts `error` ("verdict does not match findings").
