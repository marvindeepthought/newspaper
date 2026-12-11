"""`python -m pipeline.eval score ...`: the eval CLI (issue E1a; pipeline/README.md, "Scoring eval (E1a)").

Step-0 contract: the parser below is the CLI's shape; `main` raises NotImplementedError until
E1a's step 3. E1b adds its own subcommand beside `score`.

The runner is pipeline/eval/scoring.py; its docstring has the exit codes and the result format.
"""
from __future__ import annotations

import argparse
import sys


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m pipeline.eval")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("score", help="the scoring eval: agreement, must-include, excluded leaks, flips (3 reps)")
    s.add_argument("--now", required=True, help="the eval's clock, ISO time with offset; names the result file")
    s.add_argument("--out", required=True, help="eval folder: rep-<k>/score.jsonl, log.jsonl; cost.jsonl")
    s.add_argument("--split", choices=("heldout", "dev"), default="heldout",
                   help="which half of the labels (default heldout: the half the bars are defined on)")
    s.add_argument("--model", help="model id; default pipeline.llm.MODEL")
    s.add_argument("--prompt", help="score prompt version; default pipeline.score.PROMPT_VERSION")
    s.add_argument("--labels", default="config/testset/labels.jsonl", help="the owner's labels")
    s.add_argument("--manifest", default="pipeline/eval/heldout/split.json", help="the frozen held-out ids")
    s.add_argument("--bars", default="pipeline/eval/bars.yaml", help="the approved bars")
    s.add_argument("--excluded-ids", dest="excluded_ids", default="config/testset/excluded_ids.json",
                   help="labels about an excluded topic; without it the leaks bar is not measurable")
    s.add_argument("--results", default="eval/results", help="where the result file is written")
    s.add_argument("--artifacts", help="fetched-blurb cache; default artifacts/eval/<name of --out>/ (never committed)")
    s.add_argument("--sources", default="config/sources.yaml", help="feed list (allowed article hosts)")
    s.add_argument("--replies", help="recorded replies, <replies>/rep-<k>/score-<n>.json; offline, no live call")
    s.add_argument("--pages", help="offline pages, <label id>.html; no request is made")
    s.add_argument("--month-costs", dest="month_costs", action="append", default=[],
                   help="more folders whose cost.jsonl count toward the month cap (repeatable; O5)")
    s.add_argument("--dump-requests", dest="dump_requests", help="tests: write each model request here")
    return p


def main(argv: list[str]) -> int:
    raise NotImplementedError("E1a step 3")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
