"""Glue tests for ops/digest_cli.py. Rules: test_digest.py."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ops import digest_cli, guard_cli, merge_cli

NOW = datetime(2026, 12, 14, 1, 30, tzinfo=UTC)  # a Monday


def test_risk_of_reads_first_word() -> None:
    st = {"statuses": [{"context": "risk", "description": "low"}]}
    assert digest_cli.risk_of(st) == "low"
    assert digest_cli.risk_of({"statuses": [{"context": "risk", "description": "high: x; y"}]}) == "high"
    assert digest_cli.risk_of({"statuses": [{"context": "risk", "description": "lowish"}]}) == "unknown"
    assert digest_cli.risk_of(None) == "unknown"


def test_merger_of() -> None:
    assert digest_cli.merger_of({"merged_by": {"login": "newspaper-merger-kk[bot]"}}) == "enforcer"
    assert digest_cli.merger_of({"merged_by": {"login": "someone"}}) == "owner"


def test_issue_file_names_the_digest_issue() -> None:
    assert digest_cli.issue_number() == 61


def _fake(monkeypatch: Any, prs: list[dict[str, object]]) -> None:
    by_number = {int(str(p["number"])): p for p in prs}

    def api(path: str, *a: object, **k: object) -> object:
        if path.startswith("pulls/"):
            return by_number[int(path.split("/")[1])]
        if path.startswith("commits/"):
            sha = path.split("/")[1]
            return {"statuses": [{"context": "risk", "description": "low" if sha.startswith("a") else "high"}]}
        raise AssertionError(path)

    monkeypatch.setattr(guard_cli, "api", api)
    monkeypatch.setattr(guard_cli, "pages", lambda path, **k: [] if "state=open" in path else prs)


def pr(n: int, merged: str | None, sha: str = "a" * 40) -> dict[str, object]:
    return {"number": n, "title": f"PR {n}", "merged_at": merged, "head": {"sha": sha},
            "html_url": f"https://github.com/o/r/pull/{n}", "merged_by": {"login": "k"}}


def test_build_lists_last_24h_in_merge_order(monkeypatch: Any) -> None:
    _fake(monkeypatch, [pr(3, "2026-12-14T01:00:00Z"), pr(2, "2026-12-13T05:00:00Z", "b" * 40),
                        pr(1, "2026-12-12T00:00:00Z"), pr(4, None)])
    text = digest_cli.build(NOW)
    assert text is not None
    lines = [ln for ln in text.split("---")[0].splitlines() if ln.startswith("- ")]
    assert [ln.split()[1] for ln in lines] == ["[#2", "[#3"]
    assert "risk high" in lines[0] and "risk low" in lines[1]


def test_build_none_on_quiet_tuesday(monkeypatch: Any) -> None:
    _fake(monkeypatch, [pr(1, "2026-12-01T00:00:00Z")])
    assert digest_cli.build(datetime(2026, 12, 15, 1, 30, tzinfo=UTC)) is None


def test_monday_adds_weekly_pick_from_last_iso_week(monkeypatch: Any) -> None:
    _fake(monkeypatch, [pr(5, "2026-12-08T10:00:00Z"), pr(6, "2026-12-09T10:00:00Z"),
                        pr(7, "2026-12-01T10:00:00Z")])
    text = digest_cli.build(NOW)
    assert text is not None and "2026-W50" in text
    assert "#5" in text and "#6" in text and "#7" not in text


def test_quiet_monday_still_posts_the_pick(monkeypatch: Any) -> None:
    _fake(monkeypatch, [pr(5, "2026-12-08T10:00:00Z")])
    text = digest_cli.build(NOW)
    assert text is not None and "spot check" in text and "Merges to main" not in text


def test_title_cannot_ping_or_hide_text() -> None:
    from ops.digest import Merge, line

    out = line(Merge(1, "fix @someone <!-- other/repo#3", "low", "owner", "u"))
    assert "@someone" not in out and "<!--" not in out and "repo#3" not in out


def test_waiting_lists_only_high_risk_open_prs(monkeypatch: Any) -> None:
    open_prs: list[dict[str, object]] = [
        {"number": 8, "title": "workflow change", "html_url": "u8", "head": {"sha": "c" * 40},
         "labels": [{"name": "approved-by-owner"}]},
        {"number": 9, "title": "pipeline tweak", "html_url": "u9", "head": {"sha": "d" * 40}, "labels": []},
        {"number": 10, "title": "draft", "draft": True, "head": {"sha": "e" * 40}},
    ]
    by = {int(str(p["number"])): p for p in open_prs}

    def api(path: str, *a: object, **k: object) -> object:
        if path.startswith("pulls/"):
            return by[int(path.split("/")[1])]
        return {"statuses": [{"context": "guard", "state": "success"}]}

    def pages(path: str, **k: object) -> list[dict[str, object]]:
        if "actions/runs" in path:
            return [{"name": "ci", "event": "pull_request", "created_at": "t", "conclusion": "success"}]
        return open_prs if "state=open" in path else []

    monkeypatch.setattr(guard_cli, "api", api)
    monkeypatch.setattr(guard_cli, "pages", pages)
    monkeypatch.setattr(guard_cli, "rate_pr", lambda n, pr: ("low" if n == 9 else "high", []))
    monkeypatch.setattr(merge_cli, "enabled", lambda: True)
    text = digest_cli.build(datetime(2026, 12, 15, 1, 30, tzinfo=UTC))
    assert text is not None and "Waiting on you" in text
    assert "#8" in text and ": merge" in text and "#9" not in text and "#10" not in text
    monkeypatch.setattr(merge_cli, "enabled", lambda: False)  # until the switch, low risk is his too
    text = digest_cli.build(datetime(2026, 12, 15, 1, 30, tzinfo=UTC))
    assert text is not None and "#8" in text and "#9" in text and "#10" not in text
    nine = next(ln for ln in text.splitlines() if "#9 " in ln)
    assert "low risk" in nine and "label" not in nine
