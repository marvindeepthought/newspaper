"""Model evals (TDD section 12; issues E1a to E4).

E2's contract lives in `split` (the held-out split) and `leak` (the guard that
keeps held-out stories out of prompts and fixtures).

E1a's contract: `scoring` (the scoring eval runner, 3 reps), `pages` (blurbs fetched at run time,
cached only in the run's artifact folder), `bars` (the bars file, `pipeline/eval/bars.yaml`) and
`__main__` (`python -m pipeline.eval score`). pipeline/README.md, "Scoring eval (E1a)".

E1b's contract: `faithfulness` (the summary eval runner and code check), `judge` (the Opus 5.5
judge, reused by E3), `bars.check_summaries` and `python -m pipeline.eval summaries`.
pipeline/README.md, "Summary faithfulness eval (E1b)".
"""
