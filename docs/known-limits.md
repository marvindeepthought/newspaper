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
