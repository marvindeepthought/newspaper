"""M2 merge enforcer: fixture states into ops.merge.decide and merge_body (black-box)."""
from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from ops.merge import PRState, Verdict, decide, merge_body

HEAD = "a" * 40
OLD = "b" * 40
EXPECTED = ("ci", "guard", "acceptance")


def good(**changes: Any) -> PRState:
    """A state where every merge condition holds, with optional overrides."""
    base = PRState(
        number=7,
        head_sha=HEAD,
        checked_sha=HEAD,
        risk="low",
        guard_ok=True,
        checks={name: "success" for name in EXPECTED},
        expected=EXPECTED,
        behind_by=0,
        mergeable=True,
        reviewer="success",
        draft=False,
        base="main",
        enabled=True,
    )
    return replace(base, **changes)


def assert_blocked(verdict: Verdict) -> None:
    assert verdict.merge is False
    assert len(verdict.reasons) >= 1
    assert all(isinstance(r, str) and r.strip() for r in verdict.reasons)


def test_merges_when_every_condition_holds() -> None:
    verdict = decide(good())
    assert verdict.merge is True
    assert verdict.reasons == ()


def test_merges_with_extra_unexpected_checks_present() -> None:
    checks = {name: "success" for name in EXPECTED} | {"other": "failure"}
    assert decide(good(checks=checks)).merge is True


ONE_FALSE: list[tuple[str, dict[str, Any]]] = [
    ("disabled", {"enabled": False}),
    ("base_not_main", {"base": "develop"}),
    ("draft", {"draft": True}),
    ("risk_high", {"risk": "high"}),
    ("risk_medium", {"risk": "medium"}),
    ("risk_empty", {"risk": ""}),
    ("risk_upper_low", {"risk": "LOW"}),
    ("guard_failed", {"guard_ok": False}),
    ("behind_main", {"behind_by": 1}),
    ("behind_main_many", {"behind_by": 12}),
    ("conflict", {"mergeable": False}),
    ("mergeable_unknown", {"mergeable": None}),
    ("reviewer_missing", {"reviewer": None}),
    ("reviewer_failure", {"reviewer": "failure"}),
    ("reviewer_error", {"reviewer": "error"}),
    ("reviewer_pending", {"reviewer": "pending"}),
    ("push_after_checks", {"head_sha": "c" * 40}),
    ("checked_old_sha", {"checked_sha": OLD}),
    ("no_expected_checks", {"expected": ()}),
]


@pytest.mark.parametrize(
    "changes", [c for _, c in ONE_FALSE], ids=[n for n, _ in ONE_FALSE]
)
def test_any_one_false_condition_blocks_with_reason(changes: dict[str, Any]) -> None:
    assert_blocked(decide(good(**changes)))


@pytest.mark.parametrize("conclusion", ["failure", "skipped", "neutral", "cancelled", None])
def test_expected_check_not_green_blocks(conclusion: str | None) -> None:
    checks: dict[str, Any] = {name: "success" for name in EXPECTED}
    checks["guard"] = conclusion
    assert_blocked(decide(good(checks=checks)))


def test_expected_check_missing_blocks() -> None:
    checks = {name: "success" for name in EXPECTED if name != "acceptance"}
    assert_blocked(decide(good(checks=checks)))


def test_no_checks_at_all_blocks() -> None:
    assert_blocked(decide(good(checks={})))


def test_several_false_conditions_give_several_reasons() -> None:
    verdict = decide(good(draft=True, risk="high", behind_by=3, reviewer=None))
    assert_blocked(verdict)
    assert len(verdict.reasons) >= 4


def test_disabled_enforcer_still_lists_other_blockers() -> None:
    verdict = decide(good(enabled=False, guard_ok=False, mergeable=False))
    assert_blocked(verdict)
    assert len(verdict.reasons) >= 3


def test_merge_body_pins_checked_sha_and_squashes() -> None:
    assert merge_body(good()) == {"sha": HEAD, "merge_method": "squash"}


def test_merge_body_uses_checked_sha_not_later_head() -> None:
    body = merge_body(good(head_sha="c" * 40, checked_sha=OLD))
    assert body["sha"] == OLD
    assert body["merge_method"] == "squash"
