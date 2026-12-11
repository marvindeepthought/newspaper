"""`python -m pipeline run ...`: the CLI fixed in pipeline/README.md (issue H4). The runner is pipeline/run.py."""
from __future__ import annotations

import argparse
import sys

from pipeline import run as runner


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m pipeline")
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="build one edition")
    run.add_argument("--now", required=True, help="the run's clock, ISO time with offset")
    run.add_argument("--feeds", required=True, help="directory of feed files")
    run.add_argument("--editions", help="published edition files (<date>.v<n>.json); omitted = no continuing stories")
    run.add_argument("--replies", help="directory of recorded model replies")
    run.add_argument("--sources", default="config/sources.yaml", help="feed list")
    run.add_argument("--pages", help="offline full text: <story id>.html per page")
    run.add_argument("--health", help="per-feed consecutive failure counts (JSON)")
    run.add_argument("--dump-requests", dest="dump_requests", help="tests: write each model request here")
    run.add_argument("--out", required=True, help="run folder to write")
    run.add_argument("--month-costs", dest="month_costs", action="append", default=[],
                     help="more folders whose cost.jsonl count toward the month cap (repeatable; O5)")
    run.add_argument("--rerun", action="store_true", help="start the next edition version")
    run.add_argument("--from", dest="from_stage", choices=runner.STAGES, help="with --rerun: redo from this stage")
    run.add_argument("--kill-after", dest="kill_after", choices=runner.STAGES,
                     help="tests: stop after this stage, as a crash would")
    return p


def main(argv: list[str]) -> int:
    return runner.main(parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
