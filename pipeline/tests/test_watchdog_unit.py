"""P9 unit tests for the watchdog (pipeline/watchdog.py), written from the issue's criteria and the
contract in pipeline/watchdog.py's module docstring and pipeline/README.md "Watchdog" only.

Issue P9 criteria covered here:
- Unit: no edition live at 7:11 (simulated) → failure; edition live → pass
  (`test_unit_no_edition_live_at_0711_*`, `test_unit_edition_live_at_0711_*`).
- The run-missing part of criterion 35 at unit level (`test_missing_run_*`); the acceptance tests
  in tests/acceptance/pipeline/test_watchdog.py run `ops.watchdog` and are not repeated. The logic is
  tested here through `pipeline.watchdog` (functions, `main` and `python -m pipeline.watchdog`).
The rest test the contract: Verdict, run_started, edition_url, edition_live, check, parser, main.

No network: sites are `file://` folders under tmp. The https path runs through httpx2 (the repo's HTTP
client, `pipeline.fetch.httpx_getter`) with its transport replaced, so no socket is opened.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pipeline import watchdog
from pipeline.watchdog import (
    EXIT_ALERT,
    EXIT_OK,
    FETCH_TIMEOUT_S,
    LIVE_FROM,
    RUN_CHECK,
    Verdict,
    edition_live,
    edition_url,
    run_started,
)

REPO = Path(__file__).resolve().parents[2]
DATE = "2026-12-11"
DAY = date(2026, 12, 11)
YESTERDAY = "2026-12-10"
IST = timezone(timedelta(hours=5, minutes=30))
SITE_HTTPS = "https://paper.example.test"


# --- helpers ----------------------------------------------------------------------------------------


def ist(h: int, m: int, s: int = 0, day: int = 11) -> datetime:
    return datetime(2026, 12, day, h, m, s, tzinfo=IST)


def data_dir(tmp_path: Path, *folders: str) -> Path:
    """A data-branch checkout with the given `runs/...` folders (relative to `runs/`)."""
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    for f in folders:
        (data / "runs" / f).mkdir(parents=True, exist_ok=True)
    return data


def site_dir(tmp_path: Path, body: str | bytes | None = None, day: str = DATE) -> Path:
    """A file:// site folder with `editions/` and, when `body` is given, `editions/<day>.json`."""
    site = tmp_path / "site"
    (site / "editions").mkdir(parents=True, exist_ok=True)
    if body is not None:
        path = site / "editions" / f"{day}.json"
        if isinstance(body, bytes):
            path.write_bytes(body)
        else:
            path.write_text(body, encoding="utf-8")
    return site


def edition(day: str = DATE) -> str:
    return json.dumps({"schema_version": 1, "edition_date": day, "edition_version": 1,
                       "published_at": f"{day}T05:20:00+05:30", "stories": []})


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class Transport:
    """Replaces httpx2's default transport: records each request and answers with `answer`."""

    def __init__(self, answer: Callable[[httpx2.Request], httpx2.Response]) -> None:
        self.answer = answer
        self.requests: list[httpx2.Request] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> Transport:
        def handle(_self: Any, request: httpx2.Request) -> httpx2.Response:
            self.requests.append(request)
            return self.answer(request)

        monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handle)
        return self


def respond(status: int, content: bytes) -> Callable[[httpx2.Request], httpx2.Response]:
    return lambda request: httpx2.Response(status, content=content, request=request)


def fail(exc: Exception) -> Callable[[httpx2.Request], httpx2.Response]:
    def answer(request: httpx2.Request) -> httpx2.Response:
        raise exc

    return answer


def call_main(argv: list[str]) -> int:
    """`main(argv)`'s exit code, whether it returns it or argparse raises SystemExit."""
    try:
        return watchdog.main(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 1


def no_site_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args: object, **kwargs: object) -> bool:
        raise AssertionError("the site must not be read")

    monkeypatch.setattr(watchdog, "edition_live", boom)
    Transport(fail(AssertionError("the site must not be read"))).install(monkeypatch)


# --- constants and Verdict --------------------------------------------------------------------------


def test_constants_match_the_contract() -> None:
    assert RUN_CHECK.hour == 6 and RUN_CHECK.minute == 11
    assert LIVE_FROM.hour == 7 and LIVE_FROM.minute == 11
    assert (EXIT_OK, EXIT_ALERT) == (0, 1)
    assert FETCH_TIMEOUT_S == 10.0


@pytest.mark.parametrize(("status", "line", "code"), [
    ("ok", f"ok {DATE}", 0),
    ("missing-run", f"missing-run {DATE}", 1),
    ("missing-edition", f"missing-edition {DATE}", 1),
])
def test_verdict_line_and_exit_code(status: watchdog.Status, line: str, code: int) -> None:
    v = Verdict(status=status, day=DAY)
    assert v.line() == line
    assert v.exit_code() == code


def test_verdict_line_pads_the_date() -> None:
    assert Verdict(status="ok", day=date(2027, 1, 5)).line() == "ok 2027-01-05"


# --- run_started ------------------------------------------------------------------------------------


@pytest.mark.parametrize("folder", [f"{DATE}/v1", f"{DATE}/v2", f"{DATE}/v12"])
def test_run_started_any_version_folder(tmp_path: Path, folder: str) -> None:
    assert run_started(data_dir(tmp_path, folder), DAY) is True


def test_run_started_contents_do_not_matter(tmp_path: Path) -> None:
    data = data_dir(tmp_path, f"{DATE}/v1")
    assert run_started(data, DAY) is True, "an empty v1 (no summary.txt) is a started run"
    (data / "runs" / DATE / "v1" / "summary.txt").write_text("error: Boom: synthetic\n", encoding="utf-8")
    assert run_started(data, DAY) is True, "a failed run still started"


def test_run_started_no_runs_folder(tmp_path: Path) -> None:
    assert run_started(data_dir(tmp_path), DAY) is False


def test_run_started_missing_data_folder(tmp_path: Path) -> None:
    assert run_started(tmp_path / "nowhere", DAY) is False


def test_run_started_no_date_folder_only_yesterday(tmp_path: Path) -> None:
    assert run_started(data_dir(tmp_path, f"{YESTERDAY}/v1"), DAY) is False


def test_run_started_empty_date_folder(tmp_path: Path) -> None:
    assert run_started(data_dir(tmp_path, DATE), DAY) is False


@pytest.mark.parametrize("name", ["v0", "v", "v01", "1", "latest", "V1", "v1a", "state"])
def test_run_started_folders_not_named_v_n_do_not_count(tmp_path: Path, name: str) -> None:
    assert run_started(data_dir(tmp_path, f"{DATE}/{name}"), DAY) is False


def test_run_started_a_file_named_v1_is_not_a_run_folder(tmp_path: Path) -> None:
    data = data_dir(tmp_path, DATE)
    (data / "runs" / DATE / "v1").write_text("", encoding="utf-8")
    assert run_started(data, DAY) is False


def test_run_started_reads_but_never_writes(tmp_path: Path) -> None:
    data = data_dir(tmp_path, f"{YESTERDAY}/v1")
    before = snapshot(tmp_path)
    run_started(data, DAY)
    assert snapshot(tmp_path) == before
    assert sorted(p.name for p in (data / "runs").iterdir()) == [YESTERDAY], "no date folder made"


# --- edition_url ------------------------------------------------------------------------------------


@pytest.mark.parametrize(("site", "url"), [
    (SITE_HTTPS, f"{SITE_HTTPS}/editions/{DATE}.json"),
    (f"{SITE_HTTPS}/", f"{SITE_HTTPS}/editions/{DATE}.json"),
    ("https://paper.example.test/sub", f"https://paper.example.test/sub/editions/{DATE}.json"),
    ("https://paper.example.test/sub/", f"https://paper.example.test/sub/editions/{DATE}.json"),
    ("file:///srv/site", f"file:///srv/site/editions/{DATE}.json"),
    ("file:///srv/site/", f"file:///srv/site/editions/{DATE}.json"),
])
def test_edition_url_joins_with_one_slash(site: str, url: str) -> None:
    assert edition_url(site, DAY) == url


def test_edition_url_from_a_path_as_uri(tmp_path: Path) -> None:
    site = site_dir(tmp_path)
    assert edition_url(site.as_uri(), DAY) == (site / "editions" / f"{DATE}.json").as_uri()


@pytest.mark.parametrize("site", ["http://paper.example.test", "ftp://paper.example.test", "paper.example.test",
                                  "/srv/site", "", "javascript:alert(1)"])
def test_edition_url_other_schemes_are_a_value_error(site: str) -> None:
    with pytest.raises(ValueError):
        edition_url(site, DAY)


# --- edition_live: file:// --------------------------------------------------------------------------


def file_url(tmp_path: Path, body: str | bytes | None, day: str = DATE) -> str:
    return (site_dir(tmp_path, body, day) / "editions" / f"{day}.json").as_uri()


def test_edition_live_file_with_todays_date(tmp_path: Path) -> None:
    assert edition_live(file_url(tmp_path, edition()), DAY) is True


def test_edition_live_minimal_object_is_enough(tmp_path: Path) -> None:
    assert edition_live(file_url(tmp_path, json.dumps({"edition_date": DATE})), DAY) is True


@pytest.mark.parametrize("body", [
    edition(YESTERDAY),                       # another date
    json.dumps({"stories": []}),              # no edition_date
    json.dumps({"edition_date": None}),
    json.dumps({"edition_date": 20261211}),   # not an ISO string
    json.dumps({"edition_date": "11-12-2026"}),
    json.dumps([{"edition_date": DATE}]),     # not an object
    json.dumps(DATE),
    "null",
    "",
    "<html>not json</html>",
    b"\xff\xfe\x00garbage",
])
def test_edition_live_file_anything_else_is_false(tmp_path: Path, body: str | bytes) -> None:
    assert edition_live(file_url(tmp_path, body), DAY) is False


def test_edition_live_missing_file_is_false(tmp_path: Path) -> None:
    assert edition_live(file_url(tmp_path, None), DAY) is False


def test_edition_live_missing_site_folder_is_false(tmp_path: Path) -> None:
    assert edition_live((tmp_path / "nowhere" / "editions" / f"{DATE}.json").as_uri(), DAY) is False


def test_edition_live_a_folder_at_the_url_is_false(tmp_path: Path) -> None:
    site = site_dir(tmp_path)
    (site / "editions" / f"{DATE}.json").mkdir()
    assert edition_live((site / "editions" / f"{DATE}.json").as_uri(), DAY) is False


def test_edition_live_reads_but_never_writes(tmp_path: Path) -> None:
    url = file_url(tmp_path, edition())
    before = snapshot(tmp_path)
    edition_live(url, DAY)
    assert snapshot(tmp_path) == before


# --- edition_live: https (transport replaced, no socket) ----------------------------------------------


URL = f"{SITE_HTTPS}/editions/{DATE}.json"


def test_edition_live_https_with_todays_edition(monkeypatch: pytest.MonkeyPatch) -> None:
    t = Transport(respond(200, edition().encode())).install(monkeypatch)
    assert edition_live(URL, DAY) is True
    assert [(r.method, str(r.url)) for r in t.requests] == [("GET", URL)], "one GET of the edition URL"


def test_edition_live_https_uses_the_fetch_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    t = Transport(respond(200, edition().encode())).install(monkeypatch)
    edition_live(URL, DAY)
    timeout = t.requests[0].extensions.get("timeout")
    assert isinstance(timeout, dict)
    assert timeout.get("read") == FETCH_TIMEOUT_S
    assert timeout.get("connect") is not None and timeout["connect"] <= FETCH_TIMEOUT_S


@pytest.mark.parametrize(("status", "body"), [
    (200, edition(YESTERDAY).encode()),
    (200, b"<html>not json</html>"),
    (200, b"[]"),
    (200, b""),
    (404, b"<html>not found</html>"),
    (500, b"oops"),
    (503, b""),
])
def test_edition_live_https_wrong_answers_are_false_with_no_retry(monkeypatch: pytest.MonkeyPatch, status: int,
                                                                  body: bytes) -> None:
    t = Transport(respond(status, body)).install(monkeypatch)
    assert edition_live(URL, DAY) is False
    assert len(t.requests) == 1, "one GET, no retry"


@pytest.mark.parametrize("exc", [
    httpx2.ReadTimeout("synthetic timeout"),
    httpx2.ConnectTimeout("synthetic timeout"),
    httpx2.ConnectError("synthetic refusal"),
    httpx2.RemoteProtocolError("synthetic"),
    OSError("synthetic"),
])
def test_edition_live_https_errors_and_timeouts_are_false_never_raised(monkeypatch: pytest.MonkeyPatch,
                                                                       exc: Exception) -> None:
    t = Transport(fail(exc)).install(monkeypatch)
    assert edition_live(URL, DAY) is False
    assert len(t.requests) == 1, "one GET, no retry"


def test_edition_live_https_blocked_socket_is_false_never_raised() -> None:
    # No transport patch: pytest-socket refuses the socket (an IP literal, so no DNS lookup either).
    assert edition_live(f"https://127.0.0.1:9/editions/{DATE}.json", DAY) is False


# --- check: the rules -------------------------------------------------------------------------------


@pytest.mark.parametrize("now", [ist(6, 11), ist(7, 10, 59), ist(7, 11), ist(9, 0), ist(23, 59, 59), ist(0, 0)])
def test_missing_run_at_any_time(tmp_path: Path, now: datetime) -> None:
    data = data_dir(tmp_path, f"{YESTERDAY}/v1")
    v = watchdog.check(now, data, site_dir(tmp_path, edition()).as_uri())
    assert v == Verdict(status="missing-run", day=DAY)


def test_missing_run_wins_over_missing_edition_at_0711(tmp_path: Path) -> None:
    v = watchdog.check(ist(7, 11), data_dir(tmp_path), site_dir(tmp_path).as_uri())
    assert v == Verdict(status="missing-run", day=DAY)


@pytest.mark.parametrize("now", [ist(6, 11), ist(7, 0), ist(7, 10, 59)])
def test_run_started_before_0711_is_ok_without_an_edition(tmp_path: Path, now: datetime) -> None:
    v = watchdog.check(now, data_dir(tmp_path, f"{DATE}/v1"), site_dir(tmp_path).as_uri())
    assert v == Verdict(status="ok", day=DAY)


@pytest.mark.parametrize("now", [ist(7, 11), ist(7, 11, 1), ist(8, 30), ist(23, 59)])
def test_unit_no_edition_live_at_0711_is_missing_edition(tmp_path: Path, now: datetime) -> None:
    v = watchdog.check(now, data_dir(tmp_path, f"{DATE}/v1"), site_dir(tmp_path).as_uri())
    assert v == Verdict(status="missing-edition", day=DAY)
    assert v.exit_code() == EXIT_ALERT


@pytest.mark.parametrize("now", [ist(7, 11), ist(8, 30)])
def test_unit_edition_live_at_0711_passes(tmp_path: Path, now: datetime) -> None:
    v = watchdog.check(now, data_dir(tmp_path, f"{DATE}/v1"), site_dir(tmp_path, edition()).as_uri())
    assert v == Verdict(status="ok", day=DAY)
    assert v.exit_code() == EXIT_OK


@pytest.mark.parametrize("body", [edition(YESTERDAY), "not json", json.dumps([DATE])])
def test_unit_wrong_edition_at_0711_is_missing_edition(tmp_path: Path, body: str) -> None:
    v = watchdog.check(ist(7, 11), data_dir(tmp_path, f"{DATE}/v1"), site_dir(tmp_path, body).as_uri())
    assert v.status == "missing-edition"


def test_unit_yesterdays_file_does_not_count_as_today(tmp_path: Path) -> None:
    site = site_dir(tmp_path, edition(YESTERDAY), day=YESTERDAY)
    v = watchdog.check(ist(7, 11), data_dir(tmp_path, f"{DATE}/v1", f"{YESTERDAY}/v1"), site.as_uri())
    assert v.status == "missing-edition"


def test_check_https_site_live_at_0711(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = Transport(respond(200, edition().encode())).install(monkeypatch)
    v = watchdog.check(ist(7, 11), data_dir(tmp_path, f"{DATE}/v1"), SITE_HTTPS + "/")
    assert v == Verdict(status="ok", day=DAY)
    assert [str(r.url) for r in t.requests] == [URL]


def test_check_https_timeout_at_0711_is_missing_edition(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    Transport(fail(httpx2.ReadTimeout("synthetic"))).install(monkeypatch)
    v = watchdog.check(ist(7, 11), data_dir(tmp_path, f"{DATE}/v1"), SITE_HTTPS)
    assert v == Verdict(status="missing-edition", day=DAY)


@pytest.mark.parametrize("now", [ist(6, 11), ist(7, 10, 59)])
def test_site_not_read_before_0711(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, now: datetime) -> None:
    no_site_reads(monkeypatch)
    assert watchdog.check(now, data_dir(tmp_path, f"{DATE}/v1"), SITE_HTTPS).status == "ok"


def test_site_not_read_when_no_run_started(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    no_site_reads(monkeypatch)
    assert watchdog.check(ist(7, 11), data_dir(tmp_path), SITE_HTTPS).status == "missing-run"


def test_today_is_the_ist_date_of_now(tmp_path: Path) -> None:
    data = data_dir(tmp_path, f"{DATE}/v1")
    site = site_dir(tmp_path, edition()).as_uri()
    # 20:00 UTC on 10 Dec is 01:30 IST on 11 Dec: today is the 11th, before 07:11.
    assert watchdog.check(datetime(2026, 12, 10, 20, 0, tzinfo=UTC), data, site) == Verdict("ok", DAY)
    # 18:29 UTC on 10 Dec is 23:59 IST on the 10th: no run for the 10th.
    assert watchdog.check(datetime(2026, 12, 10, 18, 29, tzinfo=UTC), data, site) == Verdict(
        "missing-run", date(2026, 12, 10))


def test_live_from_is_0711_ist_whatever_the_offset(tmp_path: Path) -> None:
    data = data_dir(tmp_path, f"{DATE}/v1")
    site = site_dir(tmp_path).as_uri()  # no edition
    # 01:40:59 UTC = 07:10:59 IST; 01:41 UTC = 07:11 IST.
    assert watchdog.check(datetime(2026, 12, 11, 1, 40, 59, tzinfo=UTC), data, site).status == "ok"
    assert watchdog.check(datetime(2026, 12, 11, 1, 41, tzinfo=UTC), data, site).status == "missing-edition"
    # 07:11 at +00:00 is 12:41 IST; 06:30 at +04:00 is 08:00 IST: both past 07:11 IST.
    assert watchdog.check(datetime(2026, 12, 11, 7, 11, tzinfo=UTC), data, site).status == "missing-edition"
    plus4 = timezone(timedelta(hours=4))
    assert watchdog.check(datetime(2026, 12, 11, 6, 30, tzinfo=plus4), data, site).status == "missing-edition"
    # 07:30 at +09:00 is 04:00 IST: before 07:11.
    plus9 = timezone(timedelta(hours=9))
    assert watchdog.check(datetime(2026, 12, 11, 7, 30, tzinfo=plus9), data, site).status == "ok"


def test_check_reads_but_never_writes(tmp_path: Path) -> None:
    data = data_dir(tmp_path, f"{DATE}/v1", f"{YESTERDAY}/v1")
    site = site_dir(tmp_path, edition())
    before = snapshot(tmp_path)
    for now in (ist(6, 11), ist(7, 11)):
        watchdog.check(now, data, site.as_uri())
    watchdog.check(ist(7, 11), data_dir(tmp_path / "empty"), site.as_uri())
    after = snapshot(tmp_path)
    assert {k: v for k, v in after.items() if not k.startswith("empty")} == before


# --- parser and main --------------------------------------------------------------------------------


def argv(now: str, data: Path, site: str) -> list[str]:
    return ["--now", now, "--data", str(data), "--site", site]


def test_parser_takes_now_data_and_site() -> None:
    ns = watchdog.parser().parse_args(argv(f"{DATE}T06:11:00+05:30", Path("/d"), "file:///s"))
    assert vars(ns).keys() >= {"now", "data", "site"}


@pytest.mark.parametrize("drop", ["--now", "--data", "--site"])
def test_parser_every_flag_is_required(drop: str) -> None:
    args = argv(f"{DATE}T06:11:00+05:30", Path("/d"), "file:///s")
    i = args.index(drop)
    with pytest.raises(SystemExit) as e:
        watchdog.parser().parse_args(args[:i] + args[i + 2:])
    assert e.value.code == 2


@pytest.mark.parametrize(("now", "folders", "body", "line", "code"), [
    ("2026-12-11T06:11:00+05:30", [], None, f"missing-run {DATE}", 1),
    ("2026-12-11T06:11:00+05:30", [f"{DATE}/v1"], None, f"ok {DATE}", 0),
    ("2026-12-11T07:11:00+05:30", [f"{DATE}/v1"], None, f"missing-edition {DATE}", 1),
    ("2026-12-11T07:11:00+05:30", [f"{DATE}/v1"], "live", f"ok {DATE}", 0),
    ("2026-12-11T07:11:00+05:30", [], "live", f"missing-run {DATE}", 1),
    ("2026-12-11T01:41:00+00:00", [f"{DATE}/v2"], None, f"missing-edition {DATE}", 1),
])
def test_main_prints_exactly_one_line_and_returns_the_code(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                           now: str, folders: list[str], body: str | None,
                                                           line: str, code: int) -> None:
    data = data_dir(tmp_path, *folders)
    site = site_dir(tmp_path, edition() if body else None)
    assert call_main(argv(now, data, site.as_uri())) == code
    assert capsys.readouterr().out == line + "\n"


@pytest.mark.parametrize("now", ["2026-12-11T06:11:00", "2026-12-11 06:11", "2026-12-11", "tomorrow", ""])
def test_main_now_without_an_offset_is_a_usage_error_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                            now: str) -> None:
    data = data_dir(tmp_path, f"{DATE}/v1")
    assert call_main(argv(now, data, site_dir(tmp_path).as_uri())) == 2
    assert capsys.readouterr().out == "", "no verdict line on a usage error"


@pytest.mark.parametrize("site", ["http://paper.example.test", "ftp://paper.example.test", "paper.example.test",
                                  "/srv/site"])
def test_main_other_site_schemes_are_a_usage_error_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                          monkeypatch: pytest.MonkeyPatch, site: str) -> None:
    no_site_reads(monkeypatch)
    for now in ("2026-12-11T06:11:00+05:30", "2026-12-11T07:11:00+05:30"):
        assert call_main(argv(now, data_dir(tmp_path, f"{DATE}/v1"), site)) == 2
        assert capsys.readouterr().out == ""


def test_main_missing_flag_is_a_usage_error_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert call_main(["--now", "2026-12-11T06:11:00+05:30"]) == 2
    assert capsys.readouterr().out == ""


def run_module(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    cwd.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    return subprocess.run([sys.executable, "-m", "pipeline.watchdog", *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=60, check=False)


def test_module_cli_missing_run(tmp_path: Path) -> None:
    data = data_dir(tmp_path, f"{YESTERDAY}/v1")
    r = run_module(argv("2026-12-11T06:11:00+05:30", data, site_dir(tmp_path).as_uri()), tmp_path / "cwd")
    assert (r.returncode, r.stdout) == (1, f"missing-run {DATE}\n"), r.stderr


def test_module_cli_missing_edition_then_ok(tmp_path: Path) -> None:
    data = data_dir(tmp_path, f"{DATE}/v1")
    site = site_dir(tmp_path)
    r = run_module(argv("2026-12-11T07:11:00+05:30", data, site.as_uri()), tmp_path / "cwd")
    assert (r.returncode, r.stdout) == (1, f"missing-edition {DATE}\n"), r.stderr
    (site / "editions" / f"{DATE}.json").write_text(edition(), encoding="utf-8")
    r = run_module(argv("2026-12-11T07:11:00+05:30", data, site.as_uri()), tmp_path / "cwd")
    assert (r.returncode, r.stdout) == (0, f"ok {DATE}\n"), r.stderr


def test_module_cli_usage_error_exits_2(tmp_path: Path) -> None:
    data = data_dir(tmp_path, f"{DATE}/v1")
    r = run_module(argv("2026-12-11T06:11:00", data, site_dir(tmp_path).as_uri()), tmp_path / "cwd")
    assert r.returncode == 2 and r.stdout == "", r.stderr
    r = run_module(argv("2026-12-11T06:11:00+05:30", data, "http://paper.example.test"), tmp_path / "cwd")
    assert r.returncode == 2 and r.stdout == "", r.stderr
