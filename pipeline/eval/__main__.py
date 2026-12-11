"""`python -m pipeline.eval score ...`: the eval CLI (issue E1a; pipeline/README.md, "Scoring eval (E1a)").

E1b adds its own subcommand beside `score`.

The runner is pipeline/eval/scoring.py; its docstring has the exit codes and the result format.
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from pipeline.eval import scoring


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


def config_from(args: argparse.Namespace) -> scoring.EvalConfig:
    """The parsed `score` arguments as an `EvalConfig`; `EvalError` on a bad `--now`."""
    from pipeline import llm, score

    try:
        now = datetime.fromisoformat(args.now)
    except ValueError:
        raise scoring.EvalError(f"--now {args.now!r} is not an ISO time") from None
    if now.tzinfo is None:
        raise scoring.EvalError(f"--now {args.now!r} has no offset")
    out = Path(args.out)
    artifacts = Path(args.artifacts) if args.artifacts else Path("artifacts") / "eval" / out.name
    return scoring.EvalConfig(
        now=now, out_dir=out, split=args.split, model=args.model or llm.MODEL,
        prompt_version=args.prompt or score.PROMPT_VERSION, labels_path=Path(args.labels),
        manifest_path=Path(args.manifest), bars_path=Path(args.bars), excluded_ids_path=Path(args.excluded_ids),
        results_dir=Path(args.results), artifacts_dir=artifacts, sources_file=Path(args.sources),
        replies_dir=Path(args.replies) if args.replies else None, pages_dir=Path(args.pages) if args.pages else None,
        dump_dir=Path(args.dump_requests) if args.dump_requests else None,
        month_cost_dirs=tuple(Path(d) for d in args.month_costs),
    )


def main(argv: list[str]) -> int:
    args = parser().parse_args(argv)
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    try:
        config = config_from(args)
    except scoring.EvalError as e:
        print(f"error: {e}")
        return scoring.EXIT_BAD_INPUT
    return scoring.run(config)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
