# Rollback

🆕 How to undo a bad change. Added by M4. Every rollback is a new commit or a new version; nothing is force-pushed, deleted or rewritten (gates.md G11).

| What went wrong | Fix | Who |
| --- | --- | --- |
| A merged PR broke code or docs | `python -m ops.revert <PR number>` opens a revert PR from `main`; it goes through CI, the guard and review like any PR, then is merged | agent opens it; merging follows the merge policy |
| A bad app deploy | Revert the PR as above; once O4 exists, the merge to `main` redeploys the app with every edition. Cloudflare's dashboard rollback is the backup (TDD §11) | agent; the owner for the dashboard |
| A bad edition | `daily.yml --rerun` publishes version 2 in its own folder; version 1 stays (TDD §6) | the owner starts the run (agents get 403 on dispatch, G10) |
| Auto-merge misbehaves | Kill switch: disable the enforcer workflow in the Actions tab; every merge is the owner's again. Then revert any bad merge as above | the owner |

## Rehearsal

🆕 `ops/tests/test_revert.py` rehearses the revert on a local repo on every CI run: a merge commit and a squash commit are each reverted, and the tree afterwards matches the tree before the merge exactly, with history kept. The live rehearsal on `main` (merge a harmless docs change, revert it, check `git diff` is empty) runs once the M2 enforcer exists, so it costs no owner merges; it is a condition of switching auto-merge on (docs/issues.md).

🆕 Live rehearsal plan (9 Dec): docs rate high, so the harmless change is a comment in `pipeline/__init__.py` (low risk, `Issue: M4`). Because a low-risk merge needs the merger, the rehearsal is the first thing the merger does after the switch PR, before any feature PR: the merger merges the comment PR; `python -m ops.revert <PR>` opens the revert PR; the merger merges that; `git diff <before> main` must be empty. If any step misbehaves, the kill switch below goes on and the switch PR is reverted. Result goes in the digest and closes issue M4.

## Kill switch for auto-merge 🆕

- 🆕 **Stop the merger at once:** Actions → `merger` → "Disable workflow" (his login). The app then merges nothing. Agents acting as his account could still merge by his admin bypass, which only CLAUDE.md forbids (docs/known-limits.md). Re-enable the same way.
- 🆕 **Turn auto-merge off in code:** a PR setting `enabled: false` in `config/automerge.yaml` (high risk, so his merge). The merger keeps running as a dry run and logs why each PR is held.
- 🆕 **Revoke the app:** Settings → GitHub Apps → the merger app → Uninstall, or remove it from the `main` ruleset's bypass list. The `merger` job then fails at the token step and merges nothing.

## When a spot-checked PR should have been high risk 🆕

- 🆕 If a PR in the Monday spot check (the "Merge digest" issue, M3) should have rated high: an agent fixes the rule in `ops/risk.py` in a PR (with a test that rates that PR high), and logs a row in `interventions.md`. If the merge itself was harmful, revert it first (section above).

