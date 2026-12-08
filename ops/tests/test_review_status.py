"""Builder's tests for ops/review_status.py (issue M5)."""
from __future__ import annotations

import io
import subprocess
import urllib.error
from collections.abc import Callable
from email.message import Message
from pathlib import Path

import pytest

from ops import review_status

HEAD = "c" * 40
REPORT = "**Blocking:**\n\n- none\n\n**Non-blocking:**\n\n- a nit\n\n"


@pytest.mark.parametrize(
    "line",
    [
        "Verdict: approve",
        "verdict: approve",
        "VERDICT: APPROVE",
        "Verdict:approve",
        "`Verdict: approve`",
        "**Verdict:** approve.",
        "Verdict: approve   ",
    ],
)
def test_approve(line):
    state, desc = review_status.status_for(REPORT + line + "\n\n")
    assert state == "success"
    assert desc and len(desc) <= 140


@pytest.mark.parametrize("n", [1, 2, 17])
def test_changes_needed_counts(n):
    items = "".join(f"- f{i}.py:1 is wrong\n" for i in range(n))
    state, desc = review_status.status_for(f"**Blocking:**\n\n{items}\nVerdict: changes needed ({n} blocking)")
    assert state == "failure"
    assert f"({n} blocking)" in desc
    assert len(desc) <= 140


def test_changes_needed_lowercase_and_spacing():
    assert review_status.status_for("verdict: CHANGES NEEDED ( 3 blocking )")[0] == "failure"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "\n\n",
        REPORT,
        REPORT + "Looks good to me",
        REPORT + "Verdict: approved with nits",
        REPORT + "Verdict: changes needed",
        REPORT + "Verdict: changes needed (0 blocking)",
        REPORT + "Verdict: changes needed (two blocking)",
        REPORT + "Not a Verdict: approve",
    ],
)
def test_missing_or_malformed_verdict(text):
    assert review_status.status_for(text) == ("error", "no verdict found")


def test_verdict_not_on_last_line_does_not_count():
    # The role file says the report ends with the verdict; text after it fails closed.
    assert review_status.status_for("Verdict: approve\n\nOne more thing.")[0] == "error"


def test_only_last_verdict_line_counts():
    text = "Verdict: approve\nOn second look:\nVerdict: changes needed (1 blocking)"
    assert review_status.status_for(text)[0] == "failure"


@pytest.mark.parametrize(
    "line",
    ["Verdict: app_rove", "Verdict: ap*prove", "Ver_dict: approve", "Verdict: approve`d`", "Verdict: approve. Thanks"],
)
def test_markup_inside_the_verdict_is_not_stripped(line):
    assert review_status.status_for(REPORT + line)[0] == "error"


def blocking(*items: str) -> str:
    body = "\n".join(f"- {i}" for i in items) if items else "- none"
    return f"**Blocking:**\n\n{body}\n\n**Non-blocking:**\n\n- a nit\n- another\n\n"


def test_approve_with_blocking_items_is_an_error():
    text = blocking("ops/x.py:3 posts to the wrong SHA") + "Verdict: approve"
    assert review_status.status_for(text) == ("error", "verdict does not match findings")


@pytest.mark.parametrize("n", [1, 3])
def test_changes_needed_count_must_match_items(n):
    text = blocking("a.py:1 wrong", "b.py:2 wrong") + f"Verdict: changes needed ({n} blocking)"
    assert review_status.status_for(text) == ("error", "verdict does not match findings")


def test_changes_needed_with_none_listed_is_an_error():
    assert review_status.status_for(blocking() + "Verdict: changes needed (1 blocking)") == (
        "error",
        "verdict does not match findings",
    )


def test_matching_counts_pass():
    text = blocking("a.py:1", "b.py:2") + "Verdict: changes needed (2 blocking)"
    assert review_status.status_for(text)[0] == "failure"
    assert review_status.status_for(blocking() + "Verdict: approve")[0] == "success"


def test_blocking_section_shapes():
    nested = "## Blocking\n\n1. a.py:1 wrong\n   - detail\n   - more\n2. b.py:2 wrong\n\n## Non-blocking\n\n- nit\n\n"
    assert review_status.status_for(nested + "Verdict: changes needed (2 blocking)")[0] == "failure"
    inline = "- **Blocking:** none.\n- **Non-blocking:** a nit\n\n"
    assert review_status.status_for(inline + "Verdict: approve")[0] == "success"
    inline_item = "- **Blocking:** a.py:1 is wrong\n- **Non-blocking:** none\n\n"
    assert review_status.status_for(inline_item + "Verdict: approve")[0] == "error"
    # Non-blocking items alone never block an approval.
    assert review_status.status_for("**Non-blocking:**\n\n- a\n- b\n\nVerdict: approve")[0] == "success"


def test_without_a_blocking_section_only_the_verdict_counts():
    assert review_status.status_for("Verdict: changes needed (2 blocking)")[0] == "failure"


class FakeApi:
    def __init__(self, head: str = HEAD):
        self.head = head
        self.calls: list[tuple[str, str, dict | None]] = []

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET":
            return {"head": {"sha": self.head}}
        return {"state": body["state"]}


@pytest.fixture
def fake(monkeypatch):
    f = FakeApi()
    monkeypatch.setattr(review_status, "api", f)
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    return f


def write(tmp_path: Path, text: str) -> str:
    p = tmp_path / "report.md"
    p.write_text(text, encoding="utf-8")
    return str(p)


def test_cli_posts_success_to_the_reviewed_head(fake, tmp_path, capsys):
    assert review_status.main(["12", HEAD, write(tmp_path, REPORT + "Verdict: approve")]) == 0
    assert fake.calls[0] == ("GET", "pulls/12", None)
    method, path, body = fake.calls[1]
    assert (method, path) == ("POST", f"statuses/{HEAD}")
    assert body["context"] == "reviewer"
    assert body["state"] == "success"
    assert body["target_url"] == "https://github.com/owner/repo/pull/12"
    assert len(body["description"]) <= 140
    assert HEAD in capsys.readouterr().out


def test_cli_accepts_an_uppercase_sha(fake, tmp_path):
    assert review_status.main(["12", HEAD.upper(), write(tmp_path, REPORT + "Verdict: approve")]) == 0
    assert fake.calls[1][1] == f"statuses/{HEAD}"


def test_cli_posts_failure(fake, tmp_path):
    review_status.main(["3", HEAD, write(tmp_path, "## Blocking\n\n- a\n- b\n\nVerdict: changes needed (2 blocking)")])
    assert fake.calls[1][2]["state"] == "failure"


def test_cli_posts_error_when_no_verdict(fake, tmp_path):
    review_status.main(["3", HEAD, write(tmp_path, REPORT)])
    assert fake.calls[1][2]["state"] == "error"
    assert fake.calls[1][2]["description"] == "no verdict found"


def test_cli_posts_nothing_when_head_moved(fake, tmp_path, capsys):
    # The reviewer checked HEAD; a push since then means the verdict isn't for the new head.
    fake.head = "d" * 40
    assert review_status.main(["5", HEAD, write(tmp_path, REPORT + "Verdict: approve")]) == 1
    assert [m for m, _, _ in fake.calls] == ["GET"]
    err = capsys.readouterr().err.strip()
    assert "not posted" in err and "d" * 40 in err and HEAD in err
    assert "\n" not in err


def test_cli_refuses_a_bad_head_sha(fake, tmp_path):
    fake.head = "not-a-sha"
    assert review_status.main(["5", HEAD, write(tmp_path, "Verdict: approve")]) == 1
    assert all(m == "GET" for m, _, _ in fake.calls)


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["12"],
        ["12", "r.md"],
        ["x", HEAD, "r.md"],
        ["1", "abc123", "r.md"],
        ["1", HEAD[:-1], "r.md"],
        ["1", HEAD + "0", "r.md"],
        ["1", "g" * 40, "r.md"],
        ["1", HEAD, "r.md", "extra"],
    ],
)
def test_cli_usage(fake, argv):
    assert review_status.main(argv) == 1
    assert fake.calls == []


SECRET = "ghp_secret_token_value"


def _raise(exc: Exception) -> Callable[..., object]:
    def f(*args: object, **kwargs: object) -> object:
        raise exc

    return f


@pytest.mark.parametrize(
    ("exc", "shown"),
    [
        (
            urllib.error.HTTPError(
                "https://api.github.com/x", 403, "Forbidden", Message(), io.BytesIO(SECRET.encode())
            ),
            "HTTP 403",
        ),
        (urllib.error.URLError(OSError(f"proxy said {SECRET}")), "could not reach GitHub"),
        (subprocess.CalledProcessError(1, ["gh", "auth", "token"], output=SECRET, stderr=SECRET), "exit 1"),
    ],
)
def test_cli_reports_api_errors_briefly(monkeypatch, tmp_path, capsys, exc, shown):
    hdrs = Message()
    hdrs["Authorization"] = f"Bearer {SECRET}"
    if isinstance(exc, urllib.error.HTTPError):
        exc.hdrs = hdrs
        exc.headers = hdrs
    monkeypatch.setattr(review_status, "api", _raise(exc))
    assert review_status.main(["5", HEAD, write(tmp_path, "Verdict: approve")]) == 1
    out = capsys.readouterr()
    assert shown in out.err
    assert SECRET not in out.err + out.out
    assert "Authorization" not in out.err + out.out
    assert len(out.err.strip().splitlines()) == 1


def test_token_failure_is_reported_without_output(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setattr(
        subprocess,
        "run",
        _raise(subprocess.CalledProcessError(4, ["gh"], output=SECRET, stderr=SECRET)),
    )
    assert review_status.main(["5", HEAD, write(tmp_path, "Verdict: approve")]) == 1
    out = capsys.readouterr()
    assert "exit 4" in out.err
    assert SECRET not in out.err + out.out
