"""PRD section 12, criterion 3: the edition date is the IST date of the run.

Observed two ways (pipeline/README.md). Through fetch: the fetch window is the 24 hours
before 05:07 IST on the edition date, so which items fetch keeps shows which date the run
took (the run stops after fetch). Through publish: the edition's `edition_date` and its
published file name. `--now` is given in UTC form, so a build that takes the date from the
string's own offset gets 10 Dec and fails.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from tests.acceptance.pipeline.scenario import Scenario, Story

NON_SPORTS = ["India", "World", "Business", "Economy", "Tech", "Science"]
RUN_AT = "2026-12-10T23:37:00+00:00"  # 05:07 IST on 11 Dec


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

    r = sc.run("--kill-after", "fetch", now=RUN_AT)

    assert r.returncode == 9, r.describe()
    urls = {item["url"] for item in sc.state("fetch")["items"]}
    assert urls == {late.url, mid.url}, "fetch window is the one for the 11 Dec IST edition"
    decisions = sorted(row["decision"] for row in sc.log("fetch"))
    assert decisions == ["in_window", "in_window", "out_of_window"]


def test_criterion_3_run_at_2337_utc_on_10_dec_publishes_edition_dated_11_dec(tmp_path: Path) -> None:
    stories = [Story(f"kept{i}", topic=NON_SPORTS[i], score=9 - i % 3) for i in range(6)]
    sc = Scenario(tmp_path, stories).write()  # run folder runs/2026-12-11/v1, as production lays it out

    r = sc.run(now=RUN_AT)

    assert r.returncode == 0, r.describe()
    published = sorted(p.name for p in sc.editions.glob("*.json"))
    assert published == ["2026-12-11.v1.json"], published
    edition = json.loads((sc.editions / "2026-12-11.v1.json").read_text(encoding="utf-8"))
    assert edition["edition_date"] == "2026-12-11"
    local = json.loads((sc.out / "edition.json").read_text(encoding="utf-8"))
    assert local["edition_date"] == "2026-12-11"
