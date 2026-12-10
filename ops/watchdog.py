"""Entry point for `python -m ops.watchdog`; the logic lives in pipeline/watchdog.py (P9)."""
import sys

from pipeline.watchdog import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
