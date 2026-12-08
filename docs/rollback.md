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
