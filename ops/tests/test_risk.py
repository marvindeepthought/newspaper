"""M1 risk rule."""
from __future__ import annotations

import pytest

from ops.risk import Change, rate, reasons


def ch(*paths: str, lines: tuple[str, ...] = (), ready: bool = True, launched: bool = False) -> Change:
    return Change(paths=paths, added_lines=lines, ready_issue=ready, launched=launched)


@pytest.mark.parametrize("path", [
    ".github/workflows/ci.yml", ".claude/agents/reviewer.md", "tests/acceptance/app/deck.spec.ts",
    "tests/acceptance-pending.txt", "tests/pending.py", "pipeline/eval/bars.yaml", "pipeline/prompts/score_v1.md",
    "pipeline/meter.py", "pipeline/models.py", "pipeline/data_branch.py", "config/sources.yaml",
    "config/testset/labels.jsonl", "docs/prd.md", "docs/issues.md", "CLAUDE.md", "ops/risk.py", "ops/guard.py",
    "pyproject.toml", "requirements-ci.txt", "app/package.json", "app/package-lock.json", "app/vite.config.ts",
    "app/eslint.config.js", "app/public/_headers", "app/src/sw.ts", "app/src/events/log.ts", "app/src/export.ts",
    "pipeline/tests/conftest.py", "interventions.md", "app/playwright.config.ts", "app/tsconfig.json",
])
def test_high_risk_paths(path: str) -> None:
    assert rate(ch(path)) == "high"


@pytest.mark.parametrize(
    "path", ["pipeline/select.py", "pipeline/stages/fetch.py", "app/src/Deck.tsx", "pipeline/tests/test_select.py"]
)
def test_low_risk_code_with_ready_issue(path: str) -> None:
    assert rate(ch(path)) == "low", reasons(ch(path))


def test_unclassified_path_is_high() -> None:
    assert rate(ch("random/file.txt")) == "high"
    assert rate(ch("README.md")) == "high"


def test_rename_counts_both_sides() -> None:
    # A rename out of a protected folder lists both paths.
    assert rate(ch("ops/guard.py", "pipeline/guard.py")) == "high"


def test_no_ready_issue_is_high() -> None:
    assert rate(ch("pipeline/select.py", ready=False)) == "high"


def test_launched_is_high() -> None:
    assert rate(ch("pipeline/select.py", launched=True)) == "high"


def test_empty_change_is_high() -> None:
    assert rate(ch()) == "high"


@pytest.mark.parametrize("line", [
    'URL = "https://example.org/feed"', "host = 'feeds.example.com'", 'KEY = "sk-ant-abc"',
    "api_key = os.environ['X']", "@pytest.mark.skip", "@pytest.mark.xfail(strict=True)", "test.only('x', fn)",
    "it.skip('x')", "test.fail();",
])
def test_risky_content_is_high(line: str) -> None:
    assert rate(ch("pipeline/select.py", lines=(line,))) == "high"


def test_plain_code_lines_stay_low() -> None:
    assert rate(ch("pipeline/select.py", lines=("def select(clusters):", "    return sorted(clusters)"))) == "low"


def test_known_limits_notes_stay_low() -> None:
    assert rate(ch("pipeline/select.py", "docs/known-limits.md")) == "low"


@pytest.mark.parametrize("path", ["docs/known-limits.md.bak", "docs/known-limits/x.md", "docs/decisions.md"])
def test_known_limits_exception_is_exact(path: str) -> None:
    assert rate(ch(path)) == "high"
