"""Builder's tests for ops/review_status.py (issue M5)."""
from __future__ import annotations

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
    state, desc = review_status.status_for(REPORT + f"Verdict: changes needed ({n} blocking)")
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


def test_cli_posts_success_to_head_it_read(fake, tmp_path, capsys):
    assert review_status.main(["12", write(tmp_path, REPORT + "Verdict: approve")]) == 0
    assert fake.calls[0] == ("GET", "pulls/12", None)
    method, path, body = fake.calls[1]
    assert (method, path) == ("POST", f"statuses/{HEAD}")
    assert body["context"] == "reviewer"
    assert body["state"] == "success"
    assert body["target_url"] == "https://github.com/owner/repo/pull/12"
    assert len(body["description"]) <= 140
    assert HEAD in capsys.readouterr().out


def test_cli_posts_failure(fake, tmp_path):
    review_status.main(["3", write(tmp_path, REPORT + "Verdict: changes needed (2 blocking)")])
    assert fake.calls[1][2]["state"] == "failure"


def test_cli_posts_error_when_no_verdict(fake, tmp_path):
    review_status.main(["3", write(tmp_path, REPORT)])
    assert fake.calls[1][2]["state"] == "error"
    assert fake.calls[1][2]["description"] == "no verdict found"


def test_new_push_gets_its_own_status(fake, tmp_path):
    # The status is pinned to the head read at post time; a later head is a different SHA.
    path = write(tmp_path, REPORT + "Verdict: approve")
    review_status.main(["5", path])
    fake.head = "d" * 40
    review_status.main(["5", path])
    posted = [p for m, p, _ in fake.calls if m == "POST"]
    assert posted == [f"statuses/{HEAD}", f"statuses/{'d' * 40}"]


def test_cli_refuses_a_bad_head_sha(fake, tmp_path):
    fake.head = "not-a-sha"
    with pytest.raises(ValueError):
        review_status.main(["5", write(tmp_path, "Verdict: approve")])
    assert all(m == "GET" for m, _, _ in fake.calls)


@pytest.mark.parametrize("argv", [[], ["12"], ["x", "r.md"], ["1", "2", "3"]])
def test_cli_usage(fake, argv):
    assert review_status.main(argv) == 1
    assert fake.calls == []
