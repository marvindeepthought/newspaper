"""`python -m pipeline.analysis`: the CLI fixed in pipeline/analysis/README.md (issue P10)."""
from __future__ import annotations

import argparse
import sys


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m pipeline.analysis")
    p.add_argument("exports", nargs="+", help="one or more export files (JSON Lines)")
    p.add_argument("--today", help="IST date YYYY-MM-DD; default: today's IST date")
    p.add_argument("--interventions", help="interventions.md to count; omitted = not counted")
    p.add_argument("--since", help="first date (YYYY-MM-DD) of interventions to count")
    p.add_argument("--until", help="last date (YYYY-MM-DD) of interventions to count")
    return p


def main(argv: list[str]) -> int:
    parser().parse_args(argv)
    raise NotImplementedError("P10 build step")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
