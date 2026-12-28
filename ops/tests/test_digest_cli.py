"""Glue tests for ops/digest_cli.py. Rules: test_digest.py."""
from __future__ import annotations

import re
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from ops import digest_cli, guard_cli, merge_cli

NOW = datetime(2026, 12, 14, 1, 30, tzinfo=UTC)  # a Monday
NO_DATA = Path("no-data")  # O9: build() takes the data folder; none here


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
    text = digest_cli.build(NOW, NO_DATA)
    assert text is not None
    lines = [ln for ln in text.split("---")[0].splitlines() if ln.startswith("- ")]
    assert [ln.split()[1] for ln in lines] == ["[#2", "[#3"]
    assert "risk high" in lines[0] and "risk low" in lines[1]


def test_build_none_on_quiet_tuesday(monkeypatch: Any) -> None:
    _fake(monkeypatch, [pr(1, "2026-12-01T00:00:00Z")])
    assert digest_cli.build(datetime(2026, 12, 15, 1, 30, tzinfo=UTC), NO_DATA) is None


def test_monday_adds_weekly_pick_from_last_iso_week(monkeypatch: Any) -> None:
    _fake(monkeypatch, [pr(5, "2026-12-08T10:00:00Z"), pr(6, "2026-12-09T10:00:00Z"),
                        pr(7, "2026-12-01T10:00:00Z")])
    text = digest_cli.build(NOW, NO_DATA)
    assert text is not None and "2026-W50" in text
    assert "#5" in text and "#6" in text and "#7" not in text


def test_quiet_monday_still_posts_the_pick(monkeypatch: Any) -> None:
    _fake(monkeypatch, [pr(5, "2026-12-08T10:00:00Z")])
    text = digest_cli.build(NOW, NO_DATA)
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
    text = digest_cli.build(datetime(2026, 12, 15, 1, 30, tzinfo=UTC), NO_DATA)
    assert text is not None and "Waiting on you" in text
    assert "#8" in text and ": merge" in text and "#9" not in text and "#10" not in text
    monkeypatch.setattr(merge_cli, "enabled", lambda: False)  # until the switch, low risk is his too
    text = digest_cli.build(datetime(2026, 12, 15, 1, 30, tzinfo=UTC), NO_DATA)
    assert text is not None and "#8" in text and "#9" in text and "#10" not in text
    nine = next(ln for ln in text.splitlines() if "#9 " in ln)
    assert "low risk" in nine and "label" not in nine


# ---------------------------------------------------------------- O8-6: dispatched too, once per IST day
# Contract: pipeline/README.md, "digest.yml and ops/digest_cli.py" (Role: test-author).

DIGEST_YML = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "digest.yml"
BOT = "github-actions[bot]"
MORNING = datetime(2026, 12, 28, 1, 27, tzinfo=UTC)  # 06:57 IST on 28 Dec
ALREADY = "Digest already posted today; nothing posted."


def test_o8_6_digest_yml_has_its_schedule_and_a_dispatch_without_inputs() -> None:
    lines = [re.sub(r"(^|\s+)#.*$", "", ln).rstrip() for ln in DIGEST_YML.read_text(encoding="utf-8").splitlines()]
    start = lines.index("on:")
    end = next(i for i in range(start + 1, len(lines)) if lines[i] and not lines[i].startswith(" "))
    block = [ln for ln in lines[start + 1 : end] if ln]
    level = min(len(ln) - len(ln.lstrip()) for ln in block)
    events = [ln.strip() for ln in block if len(ln) - len(ln.lstrip()) == level]
    assert sorted(events) == ["schedule:", "workflow_dispatch:"], events
    assert [ln.strip() for ln in block if "cron:" in ln] == ['- cron: "30 1 * * *"'], block
    assert not any("inputs" in ln for ln in lines), "no dispatch inputs"


class Issue:
    """The digest issue on a fake API. Like GitHub, `since` filters on `updated_at`."""

    def __init__(self, monkeypatch: Any, now: datetime, comments: list[dict[str, Any]]) -> None:
        self.comments = comments
        self.since: list[datetime] = []
        self.posted: list[object] = []
        self.built = 0

        class Clock(datetime):
            @classmethod
            def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
                return now.astimezone(tz)

        def build(when: datetime, data: Path) -> str:
            self.built += 1
            return "the digest"

        monkeypatch.setattr(digest_cli, "datetime", Clock)
        monkeypatch.setattr(digest_cli, "build", build)
        monkeypatch.setattr(guard_cli, "api", self.api)

    def api(self, path: str, method: str = "GET", body: dict[str, object] | None = None) -> object:
        parts = urlsplit(path)
        assert parts.path == f"issues/{digest_cli.issue_number()}/comments", path
        if method == "POST":
            assert body is not None
            self.posted.append(body["body"])
            return {}
        assert method == "GET"
        query = parse_qs(parts.query, strict_parsing=True)  # an unescaped "+00:00" becomes a space and fails below
        since = datetime.fromisoformat(query["since"][0])
        self.since.append(since)
        size, page = int(query.get("per_page", ["30"])[0]), int(query.get("page", ["1"])[0])
        hits = [c for c in self.comments if datetime.fromisoformat(c["updated_at"]) >= since]
        return hits[(page - 1) * size : page * size]


def comment(created: str, login: str = BOT, updated: str | None = None) -> dict[str, Any]:
    return {"user": {"login": login}, "created_at": created, "updated_at": updated or created, "body": "x"}


@pytest.mark.parametrize("now", [MORNING, datetime(2026, 12, 28, 9, 45, tzinfo=UTC)])
def test_o8_6_posts_nothing_when_the_bot_already_posted_today(
    monkeypatch: Any, capsys: pytest.CaptureFixture[str], now: datetime
) -> None:
    issue = Issue(monkeypatch, now, [comment("2026-12-28T01:26:00Z")])
    assert digest_cli.main() == 0
    assert issue.posted == [] and issue.built == 0, "checked before building"
    assert capsys.readouterr().out == ALREADY + "\n"


def test_o8_6_asks_for_comments_since_midnight_ist_and_posts_once_when_there_are_none(monkeypatch: Any) -> None:
    issue = Issue(monkeypatch, MORNING, [])
    assert digest_cli.main() == 0
    assert issue.posted == ["the digest"]
    assert issue.since and set(issue.since) == {datetime(2026, 12, 27, 18, 30, tzinfo=UTC)}


@pytest.mark.parametrize(
    ("now", "created", "posts"),
    [
        (MORNING, "2026-12-27T18:30:00Z", False),  # 00:00 IST today, still yesterday in UTC
        (MORNING, "2026-12-27T18:29:59Z", True),  # 23:59:59 IST yesterday
        (datetime(2026, 12, 28, 18, 40, tzinfo=UTC), "2026-12-28T01:27:00Z", True),  # now 00:10 IST on the 29th
        (datetime(2026, 12, 28, 18, 40, tzinfo=UTC), "2026-12-28T18:35:00Z", False),
    ],
)
def test_o8_6_the_day_is_the_ist_day(monkeypatch: Any, now: datetime, created: str, posts: bool) -> None:
    issue = Issue(monkeypatch, now, [comment(created)])
    assert digest_cli.main() == 0
    assert issue.posted == (["the digest"] if posts else [])
    assert issue.since, "the issue's comments were listed"


@pytest.mark.parametrize(
    "other",
    [
        comment("2026-12-28T01:00:00Z", login="someone"),
        comment("2026-12-28T01:00:00Z", login="newspaper-merger-kk[bot]"),
        comment("2026-12-27T01:30:00Z", updated="2026-12-28T01:00:00Z"),  # yesterday's digest, edited today
    ],
)
def test_o8_6_only_a_bot_comment_created_today_counts(monkeypatch: Any, other: dict[str, Any]) -> None:
    issue = Issue(monkeypatch, MORNING, [other])
    assert digest_cli.main() == 0
    assert issue.posted == ["the digest"]
    assert issue.since, "the issue's comments were listed"


def test_o8_6_the_bots_comment_is_found_among_many(monkeypatch: Any) -> None:
    chatter = [comment("2026-12-27T19:00:00Z", login="someone") for _ in range(130)]
    issue = Issue(monkeypatch, MORNING, [*chatter, comment("2026-12-28T01:26:00Z")])
    assert digest_cli.main() == 0
    assert issue.posted == []


# ---------------------------------------------------------------- O9-2: a digest that fits in one comment
# Contract: ops/README.md, "Weekly Health section (issue O9)", Digest (Role: test-author).

LIMIT = 60_000
GITHUB_LIMIT = 65_536
CUT = "Cut: this digest was too long for one comment."


def long_digest(size: int) -> str:
    """`size` characters in numbered lines of 100, line end included; the last one is shorter or longer."""
    whole = "".join(f"- line {n:04d} ".ljust(99, "x") + "\n" for n in range(size // 100 + 1))
    return whole[: size - 1] + "z"


@pytest.mark.parametrize("size", [1, 59_999, LIMIT])
def test_o9_2_fit_leaves_a_digest_up_to_the_limit_alone(size: int) -> None:
    text = long_digest(size)
    assert len(text) == size
    assert digest_cli.fit(text) == text


@pytest.mark.parametrize("size", [LIMIT + 1, GITHUB_LIMIT, 200_000])
def test_o9_2_fit_cuts_a_longer_digest_at_a_line_end_and_says_so(size: int) -> None:
    text = long_digest(size)
    got = digest_cli.fit(text)
    assert len(got) <= GITHUB_LIMIT
    *kept, last = got.splitlines()
    assert last == CUT
    kept = [ln for ln in kept if ln]
    assert kept == text.splitlines()[: len(kept)], "the start of the digest, in whole lines"
    assert LIMIT - 200 <= len("\n".join(kept)) <= LIMIT, "no more is lost than needed"


def test_o9_2_main_posts_a_long_digest_cut_to_fit(monkeypatch: Any) -> None:
    issue = Issue(monkeypatch, MORNING, [])
    text = "Waiting on you (1 PR)\n\n" + long_digest(80_000)
    monkeypatch.setattr(digest_cli, "build", lambda now, data: text)
    assert digest_cli.main() == 0
    assert len(issue.posted) == 1
    body = str(issue.posted[0])
    assert len(body) <= GITHUB_LIMIT, len(body)
    assert body.startswith("Waiting on you (1 PR)\n\n- line 0000 ") and body.splitlines()[-1] == CUT
