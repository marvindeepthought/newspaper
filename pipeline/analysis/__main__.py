"""`python -m pipeline.analysis`: the CLI fixed in pipeline/analysis/README.md (issue P10)."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from pipeline.analysis.usage import AnalysisError, build_report, ist_today


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m pipeline.analysis")
    p.add_argument("exports", nargs="+", help="one or more export files (JSON Lines)")
    p.add_argument("--today", help="IST date YYYY-MM-DD; default: today's IST date")
    p.add_argument("--interventions", help="interventions.md to count; omitted = not counted")
    p.add_argument("--since", help="first date (YYYY-MM-DD) of interventions to count")
    p.add_argument("--until", help="last date (YYYY-MM-DD) of interventions to count")
    return p


def main(argv: list[str]) -> int:
    args = parser().parse_args(argv)
    try:
        today = date.fromisoformat(args.today).isoformat() if args.today else ist_today()
        since = date.fromisoformat(args.since) if args.since else None
        until = date.fromisoformat(args.until) if args.until else None
        report = build_report(
            [Path(p) for p in args.exports],
            today,
            interventions=Path(args.interventions) if args.interventions else None,
            since=since,
            until=until,
        )
    except (OSError, ValueError, AnalysisError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
