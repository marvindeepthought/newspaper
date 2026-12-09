"""PRD section 12, criterion 3: the edition date is the IST date of the run.

Observed through fetch (pipeline/README.md): the fetch window is the 24 hours before
05:07 IST on the edition date, so which items fetch keeps shows which date the run
took. The run stops after fetch (--kill-after); no model reply is needed.
"""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from tests.acceptance.pipeline.scenario import Scenario, Story


def test_criterion_3_run_at_2337_utc_on_10_dec_makes_the_11_dec_edition(tmp_path: Path) -> None:
    utc = UTC
    # 05:00 IST on 11 Dec: inside the 11 Dec window (10 Dec 05:07 to 11 Dec 05:07 IST),
    # after the end of the 10 Dec window.
    late = Story("late", published=datetime(2026, 12, 10, 23, 30, tzinfo=utc))
    # 05:30 IST on 10 Dec: inside the 11 Dec window only.
    mid = Story("mid", published=datetime(2026, 12, 10, 0, 0, tzinfo=utc))
    # 05:00 IST on 10 Dec: inside the 10 Dec window, before the 11 Dec one.
    early = Story("early", published=datetime(2026, 12, 9, 23, 30, tzinfo=utc))
    sc = Scenario(tmp_path, [late, mid, early]).write()

    r = sc.run("--kill-after", "fetch", now="2026-12-10T23:37:00+00:00")

    assert r.returncode == 9, r.describe()
    urls = {item["url"] for item in sc.state("fetch")["items"]}
    assert urls == {late.url, mid.url}, "fetch window is the one for the 11 Dec IST edition"
    decisions = sorted(row["decision"] for row in sc.log("fetch"))
    assert decisions == ["in_window", "in_window", "out_of_window"]
