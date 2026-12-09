"""H4: the edition schema (TDD section 4) and validate_edition, black-box.

Fixtures are synthetic words only; no fetched article text.
"""
from __future__ import annotations

import copy
import hashlib
from typing import Any

import pytest

from pipeline.edition import load_schema, validate_edition

TOPICS = ["India", "World", "Business", "Economy", "Sports", "Tech", "Science"]


def words(n: int, stem: str = "word") -> str:
    return " ".join(f"{stem}{i}" for i in range(n))


def make_story(i: int) -> dict[str, Any]:
    return {
        "id": hashlib.sha256(f"https://example.test/story/{i}".encode()).hexdigest()[:16],
        "headline": words(8, "head"),
        "summary": words(60, "sum"),
        "why": words(30, "why"),
        "topic": TOPICS[i % len(TOPICS)],
        "score": 10 - (i // 2) % 11,
        "is_update": i % 3 == 0,
        "sources": [{"name": f"Source {i}", "url": f"https://example.test/story/{i}"}],
    }


def make_edition(n_stories: int = 20) -> dict[str, Any]:
    stories = [make_story(i) for i in range(n_stories)]
    stories.sort(key=lambda s: s["score"], reverse=True)
    return {
        "schema_version": 1,
        "edition_date": "2026-12-11",
        "edition_version": 1,
        "published_at": "2026-12-11T05:30:00+05:30",
        "stories": stories,
    }


def with_story(**changes: Any) -> dict[str, Any]:
    edition = make_edition()
    edition["stories"][0].update(changes)
    return edition


# --- valid fixture and edge passes -------------------------------------------------


def test_valid_20_story_fixture_passes() -> None:
    assert validate_edition(make_edition(20)) == []


def test_zero_stories_passes() -> None:
    assert validate_edition(make_edition(0)) == []


def test_12_word_headline_passes() -> None:
    assert validate_edition(with_story(headline=words(12))) == []


def test_50_word_summary_passes() -> None:
    assert validate_edition(with_story(summary=words(50))) == []


def test_70_word_summary_passes() -> None:
    assert validate_edition(with_story(summary=words(70))) == []


def test_why_null_passes() -> None:
    assert validate_edition(with_story(why=None)) == []


def test_45_word_why_passes() -> None:
    assert validate_edition(with_story(why=words(45))) == []


# --- each failing case -------------------------------------------------------------


def assert_fails(edition: object) -> None:
    errors = validate_edition(edition)
    assert isinstance(errors, list)
    assert errors, "expected at least one error"
    assert all(isinstance(e, str) and e for e in errors)


def test_21_stories_fails() -> None:
    edition = make_edition(20)
    edition["stories"].append(make_story(20))
    assert_fails(edition)


def test_71_word_summary_fails() -> None:
    assert_fails(with_story(summary=words(71)))


def test_49_word_summary_fails() -> None:
    assert_fails(with_story(summary=words(49)))


def test_13_word_headline_fails() -> None:
    assert_fails(with_story(headline=words(13)))


def test_46_word_why_fails() -> None:
    assert_fails(with_story(why=words(46)))


def test_unknown_topic_fails() -> None:
    assert_fails(with_story(topic="Politics"))


@pytest.mark.parametrize(
    "url",
    ["ftp://example.test/story/1", "javascript:alert(1)", "example.test/story/1", "file:///etc/passwd"],
)
def test_non_http_source_url_fails(url: str) -> None:
    assert_fails(with_story(sources=[{"name": "Source", "url": url}]))


def test_score_11_fails() -> None:
    assert_fails(with_story(score=11))


def test_missing_sources_fails() -> None:
    edition = make_edition()
    del edition["stories"][0]["sources"]
    assert_fails(edition)


def test_empty_sources_fails() -> None:
    assert_fails(with_story(sources=[]))


def test_extra_story_field_fails() -> None:
    assert_fails(with_story(reasoning="model notes"))


def test_extra_top_level_field_fails() -> None:
    edition = make_edition()
    edition["cost"] = 0.12
    assert_fails(edition)


def test_errors_are_sorted() -> None:
    edition = make_edition()
    edition["stories"][0]["score"] = 11
    edition["stories"][1]["topic"] = "Politics"
    edition["stories"][2]["headline"] = words(13)
    errors = validate_edition(edition)
    assert len(errors) >= 3
    assert errors == sorted(errors)


def test_validate_does_not_mutate_input() -> None:
    edition = with_story(score=11)
    before = copy.deepcopy(edition)
    validate_edition(edition)
    assert edition == before


# --- schema matches TDD section 4 field by field ------------------------------------

TDD_TOP_LEVEL_FIELDS = {"schema_version", "edition_date", "edition_version", "published_at", "stories"}
TDD_STORY_FIELDS = {"id", "headline", "summary", "why", "topic", "score", "is_update", "sources"}
TDD_SOURCE_FIELDS = {"name", "url"}


def test_schema_top_level_fields_match_tdd() -> None:
    schema = load_schema()
    assert set(schema["properties"]) == TDD_TOP_LEVEL_FIELDS
    assert set(schema["required"]) == TDD_TOP_LEVEL_FIELDS
    assert schema["additionalProperties"] is False


def test_schema_story_fields_match_tdd() -> None:
    story = load_schema()["$defs"]["story"]
    assert set(story["properties"]) == TDD_STORY_FIELDS
    assert set(story["required"]) == TDD_STORY_FIELDS
    assert story["additionalProperties"] is False
    source = story["properties"]["sources"]["items"]
    assert set(source["properties"]) == TDD_SOURCE_FIELDS
    assert source["additionalProperties"] is False


def test_schema_topic_enum_matches_tdd() -> None:
    story = load_schema()["$defs"]["story"]
    assert story["properties"]["topic"]["enum"] == TOPICS
