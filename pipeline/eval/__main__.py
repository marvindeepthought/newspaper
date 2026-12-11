"""`python -m pipeline.eval score|summaries|calibration-bundle|calibration-desk|calibration-import|calibrate|
pick|pick-import|cost-report ...`: the eval CLI (issues E1a, E1b, E3 and 🆕 E4; pipeline/README.md, "Scoring
eval (E1a)", "Summary faithfulness eval (E1b)", "Judge calibration (E3)" and "Model pick (E4)").

The runners are pipeline/eval/scoring.py, pipeline/eval/faithfulness.py, pipeline/eval/calibration.py and 🆕
pipeline/eval/pick.py; their docstrings have the exit codes and the result formats.
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from pipeline.eval import calibration, faithfulness, pick, scoring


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
    f = sub.add_parser("summaries", help="the summary faithfulness eval: code check and Opus 5.5 judge (E1b)")
    f.add_argument("--now", required=True, help="the eval's clock, ISO time with offset; names the result file")
    f.add_argument("--out", required=True,
                   help="eval folder: summary.jsonl, log.jsonl, checks.jsonl, judge.jsonl, cost.jsonl")
    f.add_argument("--split", choices=("heldout", "dev"), default="heldout",
                   help="which half of the labels (default heldout)")
    f.add_argument("--model", help="summary model id; default pipeline.llm.MODEL")
    f.add_argument("--prompt", help="summarise prompt version; default pipeline.summarise.PROMPT_VERSION")
    f.add_argument("--judge-prompt", dest="judge_prompt",
                   help="judge rubric version, pipeline/eval/<version>.md; default pipeline.eval.judge.PROMPT_VERSION")
    f.add_argument("--limit", type=int, help="only the first n usable stories (never a passing eval under 60)")
    f.add_argument("--labels", default="config/testset/labels.jsonl", help="the owner's labels")
    f.add_argument("--manifest", default="pipeline/eval/heldout/split.json", help="the frozen held-out ids")
    f.add_argument("--bars", default="pipeline/eval/bars.yaml", help="the approved bars")
    f.add_argument("--results", default="eval/results", help="where the result file is written")
    f.add_argument("--artifacts", help="page-text cache; default artifacts/eval/<name of --out>/ (never committed)")
    f.add_argument("--sources", default="config/sources.yaml", help="feed list (allowed article hosts)")
    f.add_argument("--replies", help="recorded replies, summarise-<id>.json and judge-<id>.json; offline")
    f.add_argument("--pages", help="offline pages, <label id>.html; no request is made")
    f.add_argument("--month-costs", dest="month_costs", action="append", default=[],
                   help="more folders whose cost.jsonl count toward the month cap (repeatable; O5)")
    f.add_argument("--dump-requests", dest="dump_requests", help="tests: write each model request here")
    _calibration_parsers(sub)
    _pick_parsers(sub)
    return p


def _calibration_parsers(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """🆕 E3's four subcommands (pipeline/README.md, "Judge calibration (E3)")."""
    b = sub.add_parser("calibration-bundle",
                       help="dev-run only: summarise and judge the dev-half calibration stories into a bundle (E3)")
    b.add_argument("--now", required=True, help="the run's clock, ISO time with offset")
    b.add_argument("--out", required=True, help="working folder: summary.jsonl, log.jsonl, judge.jsonl, cost.jsonl")
    b.add_argument("--bundle", required=True, help="where the bundle is written (must not exist or be empty)")
    b.add_argument("--count", type=int, help=f"judged items to collect; default {calibration.BUNDLE_COUNT}")
    b.add_argument("--hosts", help="comma-separated article hosts; default " + ",".join(calibration.HOSTS))
    b.add_argument("--labels", default="config/testset/labels.jsonl", help="the owner's labels")
    b.add_argument("--manifest", default="pipeline/eval/heldout/split.json", help="the frozen held-out ids")
    b.add_argument("--bars", default="pipeline/eval/bars.yaml", help="the approved bars")
    b.add_argument("--sources", default="config/sources.yaml", help="feed list (allowed article hosts)")
    b.add_argument("--artifacts", help="page-text cache; default artifacts/eval/<name of --out>/ (never committed)")
    b.add_argument("--replies", help="recorded replies, summarise-<id>.json and judge-<id>.json; offline")
    b.add_argument("--pages", help="offline pages, <label id>.html; no request is made")
    b.add_argument("--month-costs", dest="month_costs", action="append", default=[],
                   help="more folders whose cost.jsonl count toward the month cap (repeatable; O5)")
    b.add_argument("--dump-requests", dest="dump_requests", help="tests: write each model request here")
    d = sub.add_parser("calibration-desk", help="check a bundle, re-fetch its sources, write the desk seed (E3)")
    d.add_argument("--bundle", required=True, help="the unzipped bundle (outside the checkout)")
    d.add_argument("--seed", required=True, help="seed file; only under artifacts/ or outside the checkout")
    d.add_argument("--labels", default="config/testset/labels.jsonl", help="the owner's labels")
    d.add_argument("--manifest", default="pipeline/eval/heldout/split.json", help="the frozen held-out ids")
    d.add_argument("--bars", default="pipeline/eval/bars.yaml", help="the approved bars")
    d.add_argument("--sources", default="config/sources.yaml", help="feed list (allowed article hosts)")
    d.add_argument("--artifacts", help="page-text cache; default artifacts/eval/calibration-desk/")
    d.add_argument("--pages", help="offline pages, <label id>.html; no request is made")
    i = sub.add_parser("calibration-import", help="write his grades and the judge's stripped verdicts (E3)")
    i.add_argument("--bundle", required=True, help="the unzipped bundle")
    i.add_argument("--seed", required=True, help="the desk seed the grades were made on")
    i.add_argument("--answers", required=True, help="his desk grades, {item: {groundedness, faithfulness}}")
    i.add_argument("--grades-out", dest="grades_out", default=str(calibration.GRADES_PATH),
                   help="his grades (protected path)")
    i.add_argument("--verdicts-out", dest="verdicts_out",
                   help="the judge's verdicts; default pipeline/eval/calibration/verdicts-<judge prompt>.jsonl")
    i.add_argument("--labels", default="config/testset/labels.jsonl", help="the owner's labels")
    i.add_argument("--manifest", default="pipeline/eval/heldout/split.json", help="the frozen held-out ids")
    i.add_argument("--bars", default="pipeline/eval/bars.yaml", help="the approved bars")
    c = sub.add_parser("calibrate", help="agreement of the judge with his 20 grades; the judge bars (E3)")
    c.add_argument("--now", required=True, help="ISO time with offset; names the result file")
    c.add_argument("--grades", default=str(calibration.GRADES_PATH), help="his grades")
    c.add_argument("--verdicts", default="pipeline/eval/calibration/verdicts-judge_v1.jsonl",
                   help="the judge's stripped verdicts")
    c.add_argument("--bars", default="pipeline/eval/bars.yaml", help="the approved bars")
    c.add_argument("--results", default="eval/results", help="where the result file is written")


def _pick_parsers(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """🆕 E4's three subcommands (pipeline/README.md, "Model pick (E4)"); step-0 stubs."""
    k = sub.add_parser("pick", help="dev-run only: score and summaries evals per model, cheapest passing model (E4)")
    k.add_argument("--now", required=True, help="the run's clock, ISO time with offset; names every result file")
    k.add_argument("--out", required=True, help="pick folder: one <step>-<model>/ sub-eval folder each")
    k.add_argument("--steps", default=",".join(pick.STEPS), help="comma-separated steps; default score,summaries")
    k.add_argument("--labels", default="config/testset/labels.jsonl", help="the owner's labels")
    k.add_argument("--manifest", default="pipeline/eval/heldout/split.json", help="the frozen held-out ids")
    k.add_argument("--bars", default="pipeline/eval/bars.yaml", help="the approved bars")
    k.add_argument("--excluded-ids", dest="excluded_ids", default="config/testset/excluded_ids.json",
                   help="labels about an excluded topic (required here)")
    k.add_argument("--results", default="eval/results", help="where every result file is written")
    k.add_argument("--artifacts", help="page caches; default artifacts/eval/<name of --out>/<step>/ (never committed)")
    k.add_argument("--sources", default="config/sources.yaml", help="feed list (allowed article hosts)")
    k.add_argument("--replies", help="offline: <replies>/<step>-<model>/ in each eval's own layout")
    k.add_argument("--pages", help="offline pages, <label id>.html; no request is made")
    k.add_argument("--month-costs", dest="month_costs", action="append", default=[],
                   help="more folders whose cost.jsonl count toward the month cap (repeatable; O5)")
    m = sub.add_parser("pick-import", help="check the unzipped dev-run-<n> artifact and copy its results (E4)")
    m.add_argument("--artifact", required=True, help="the unzipped dev-run-<n> folder (outside the checkout)")
    m.add_argument("--results", default="eval/results", help="where the result files are copied")
    r = sub.add_parser("cost-report", help="write docs/cost.md from a pick file and the real recording (E4)")
    r.add_argument("--pick", required=True, help="the committed pick-<ts>.json")
    r.add_argument("--recording", default=str(pick.RECORDING), help="the committed real recording set")
    r.add_argument("--results", default="eval/results", help="where the pick's sub-results live")
    r.add_argument("--out", default="docs/cost.md", help="the report; never overwritten")


PICK_COMMANDS = {
    "pick": pick.run_pick,
    "pick-import": pick.run_import,
    "cost-report": pick.run_cost_report,
}


CALIBRATION_COMMANDS = {
    "calibration-bundle": calibration.run_bundle,
    "calibration-desk": calibration.run_desk,
    "calibration-import": calibration.run_import,
    "calibrate": calibration.run_calibrate,
}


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
    if args.command in CALIBRATION_COMMANDS:
        return CALIBRATION_COMMANDS[args.command](args)
    if args.command in PICK_COMMANDS:
        return PICK_COMMANDS[args.command](args)
    if args.command == "summaries":
        try:
            summaries_config = faithfulness.config_from(args)
        except scoring.EvalError as e:
            print(f"error: {e}")
            return scoring.EXIT_BAD_INPUT
        return faithfulness.run(summaries_config)
    try:
        config = config_from(args)
    except scoring.EvalError as e:
        print(f"error: {e}")
        return scoring.EXIT_BAD_INPUT
    return scoring.run(config)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
