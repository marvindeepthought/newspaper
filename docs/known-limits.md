# Known limits

🆕 Dormant code, known gaps and "revisit when" notes. Each is added in the PR that creates it. H1 extends this file.

## Guard (`.github/workflows/guard.yml`, `ops/guard.py`), added by H3

- **It stops mistakes, not a determined cheater.** Agents post as the owner's GitHub account, so a label an agent adds looks like his. The rule that agents never add `approved-by-owner` is a convention; his review and merge are the real gate.
- **It runs main's copy.** The workflow uses `pull_request_target`, so the workflow file and `ops/guard.py` come from `main`. A pull request that changes the guard is judged by the old guard, and the change takes effect only after he merges it. The first PR that moves the guard to this trigger gets no `guard` run at all and is merged by his bypass.
- **A same-named check can be faked.** A pull request can add a workflow with a job called `guard` that passes. Adding a workflow is itself a protected change, so the real guard fails on it, but two `guard` checks then show. He reads the guard run's link on the batch list, not the check name. Revisit when M2 reads the run by workflow path.
- **A push whose changes can't be read** (for example after a force-push that made the old head unreachable) is treated as touching a protected path, so the label comes off.
- **The label covers commits, not intent.** After he labels, any push touching a protected path removes the label; pushes touching only unprotected paths keep it.
- **`ops/guard_cli.py`** (the API and git glue) has no unit tests; it is exercised by the guard's live runs on real pull requests. Revisit when H2's CI exists.
