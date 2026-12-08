# Agent instructions

- Read docs/decisions.md and the relevant section of docs/tdd.md before changing anything. Where they differ, the newest Locked line wins.
- Never merge a pull request; Kirushanth merges.
- Never edit .github/workflows/, tests/acceptance/, eval held-out labels or eval bars without the approved-by-owner label.
- Never commit fetched article text, secrets, or usage exports. The repo is public.
- CI never calls a paid API. Every model call logs tokens and cost; every run stops at its budget.
- Log any time Kirushanth had to step in, in interventions.md.
