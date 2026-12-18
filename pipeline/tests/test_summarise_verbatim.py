"""E4 go-live blocker: verbatim-copy retry in summarise (red tests).

The owner's dev run of 18 Dec made a summary that held 20 or more words copied verbatim from the
fetched page. `pipeline.datawriter` refuses that commit (exit 4), so no edition publishes. These
tests come only from the contract in pipeline/README.md ("Verbatim-copy retry"), the datawriter
docstring (WINDOW_WORDS, page windows, RSS windows exempt) and the summarise docstring. They were
never written from an implementation.

Contract, in short:
- A reply that parses is checked for length and for a copy. A field (headline, summary, why, as
  stored) is a copy when it holds a run of `datawriter.WINDOW_WORDS` (20) `str.split()` words that
  is a page window and not an RSS window. Page windows come from every `from_rss` false
  `Body.sources[]` text of every body passed to `run`, each source on its own. RSS windows come from
  `from_rss` true sources and from `<out>/state/fetch.json` titles and descriptions.
- A copy at attempt 1 retries once with the original request plus one user note (at most 60 words;
  120 when combined with the length note). The note says `copied` and `paraphrase`, names the field,
  and holds no copied, source or reply words.
- A copy at attempt 2 drops the story (`summary_failed`, reason names `verbatim`). The run publishes
  the rest, and the datawriter accepts the commit.

Every test that checks a "not a copy" case runs a control story B in the same run, one that does copy,
so the test checks both sides of the rule. Fixtures are invented words, never fetched text. Every
reply is scripted (no model call, no socket). The clock is fixed.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from pipeline import datawriter as dw
from pipeline import stages, summarise
from pipeline.ids import story_id
from pipeline.models import (
    Body,
    FeedItem,
    FetchOutput,
    FullTextOutput,
    RunContext,
    Selected,
    SelectOutput,
    Source,
    SourceText,
    ThinOutput,
)
from pipeline.tests.test_datawriter import TODAY, Repo
from pipeline.tests.test_datawriter import _git_env as _git_env  # autouse fixture: isolated, fixed-date git
from pipeline.tests.test_datawriter import repo as repo  # fixture: a `data` checkout with a local bare origin
from pipeline.tests.test_summarise import (
    MARK,
    SRC_VOCAB,
    VOCAB,
    FakeTransport,
    failed_lines,
    jsonl,
    meter,
    reply,
    reply_data,
    words,
)

NOTE_MAX_WORDS = 60
COMBINED_NOTE_MAX_WORDS = 120
W = dw.WINDOW_WORDS
IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 11, 5, 7, tzinfo=IST)
HOST = "news.example.test"
HOST2 = "wire.example.test"

# Invented page words: distinct tokens, none in VOCAB (reply words) or SRC_VOCAB.
PAGE_A = [f"plo{i:02d}rin" for i in range(80)]
PAGE_B = [f"gru{i:02d}mat" for i in range(80)]
PAGE_WORDS = set(PAGE_A) | set(PAGE_B)


def url(name: str, host: str = HOST) -> str:
    return f"https://{host}/story/{name}"


A = story_id(url("a"))
B = story_id(url("b"))


def sel(sid: str, name: str) -> Selected:
    return Selected(cluster_id=sid, story_id=sid, topic="India", score=7, is_update=False,
                    sources=[Source(name="Wire 0", url=url(name))])


def page(text_words: Sequence[str], name: str, i: int = 0) -> SourceText:
    return SourceText(name=f"Wire {i}", url=url(f"{name}/{i}"), text=" ".join(text_words), from_rss=False)


def rss(text_words: Sequence[str], name: str, i: int = 1) -> SourceText:
    return SourceText(name=f"Wire {i}", url=url(f"{name}/{i}", HOST2), text=" ".join(text_words), from_rss=True)


def mkbody(sid: str, sources: Sequence[SourceText], from_rss: bool = False) -> Body:
    return Body(story_id=sid, text="\n\n".join(s.text for s in sources), from_rss=from_rss, sources=list(sources))


def body_a(*extra: SourceText) -> Body:
    return mkbody(A, [page(PAGE_A, "a"), *extra])


def body_b() -> Body:
    return mkbody(B, [page(PAGE_B, "b")])


def with_copy(copied: str, filler: int = 40) -> str:
    """A summary of `filler` reply words then the copied run (60 words for a 20-word copy)."""
    return f"{words(filler, 1)} {copied}"


def run_of(page_words: Sequence[str], start: int, n: int = W, sep: str = " ") -> str:
    return sep.join(page_words[start:start + n])


def copying(page_words: Sequence[str] = PAGE_A, start: int = 30, field: str = "summary") -> dict[str, Any]:
    if field == "why":
        return reply(reply_data(why=f"{words(20, 2)} {run_of(page_words, start)}"))
    return reply(reply_data(summary_text=with_copy(run_of(page_words, start))))


def ctx(tmp_path: Path, out: Path | None = None) -> RunContext:
    return RunContext(now=NOW, edition_date=NOW.date(), edition_version=1, feeds_dir=tmp_path / "feeds",
                      out_dir=out or tmp_path / "runs" / "2026-12-11" / "v1")


def run(tmp_path: Path, script: Mapping[str, Sequence[Any]], bodies: Sequence[Body], c: RunContext | None = None,
        stories: Sequence[Selected] | None = None) -> tuple[FakeTransport, RunContext, Any]:
    t = FakeTransport({f"summarise-{k}": list(v) for k, v in script.items()})
    c = c or ctx(tmp_path)
    stories = list(stories or [sel(b.story_id, "a" if b.story_id == A else "b") for b in bodies])
    out = summarise.run(c, SelectOutput(stories=stories), FullTextOutput(bodies=list(bodies)),
                        ThinOutput(kept=[s.story_id for s in stories], thin=[]), meter=meter(c, t))
    return t, c, out


def sends(t: FakeTransport, sid: str) -> list[Mapping[str, object]]:
    return [req for name, req in t.sent if name == f"summarise-{sid}"]


def kept(c: RunContext) -> dict[str, dict[str, Any]]:
    return {r["story_id"]: r for r in jsonl(c, "summary.jsonl")}


def text_of(message: Mapping[str, Any]) -> str:
    content = message["content"]
    if isinstance(content, str):
        return content
    return "\n".join(b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text")


def note_of(t: FakeTransport, sid: str) -> str:
    reqs = sends(t, sid)
    assert len(reqs) == 2, f"story {sid}: expected one retry after a verbatim copy, got {len(reqs)} call(s)"
    first, retry = reqs
    assert {k: v for k, v in retry.items() if k != "messages"} == {k: v for k, v in first.items() if k != "messages"}
    orig, again = first["messages"], retry["messages"]
    assert isinstance(orig, list) and isinstance(again, list)
    assert again[:len(orig)] == orig, "the original messages are repeated unchanged"
    assert len(again) == len(orig) + 1, "exactly one note is added"
    assert again[-1]["role"] == "user"
    return text_of(again[-1])


def has_number(text: str, n: int) -> bool:
    return re.search(rf"(?<![\d.]){n}(?![\d.])", text) is not None


def assert_clean_note(note: str, limit: int = NOTE_MAX_WORDS) -> None:
    assert 0 < len(note.split()) <= limit
    low = note.lower()
    assert "copied" in low, "the note says the reply copied words from the source"
    assert "paraphrase" in low, "the note asks for a paraphrase"
    leaked = sorted(w for w in PAGE_WORDS if w in note)
    assert not leaked, f"copied/source words in the note: {leaked[:3]}"
    assert MARK not in note and "<source" not in note
    assert not any(re.search(rf"\b{w}\b", note) for w in SRC_VOCAB), "source words in the note"
    assert not any(re.search(rf"\b{w}\b", note) for w in VOCAB), "reply text in the note"


def assert_control_retried(t: FakeTransport, c: RunContext) -> None:
    """Story B copied PAGE_B at attempt 1 and replied cleanly at attempt 2: retried and kept."""
    assert len(sends(t, B)) == 2, "control: story B's 20-word page copy is retried"
    assert B in kept(c)
    assert not any(w in kept(c)[B]["summary"] for w in PAGE_B)


CONTROL = {B: [copying(PAGE_B, 10), reply()]}


# --- attempt 1 copies, the retry is clean: kept -----------------------------------------------------


@pytest.mark.parametrize("field", ["summary", "why"])
def test_verbatim_copy_at_attempt_1_then_clean_retry_is_kept(tmp_path: Path, field: str) -> None:
    clean = reply_data(summary_text=words(62, 3))
    t, c, out = run(tmp_path, {A: [copying(field=field), reply(clean)]}, [body_a()])
    assert len(sends(t, A)) == 2, "a 20-word page copy at attempt 1 is retried once"
    assert failed_lines(c) == []
    assert kept(c)[A]["summary"] == clean["summary"], "the retry's clean reply is the one kept"
    assert [s.story_id for s in out.summaries] == [A]


@pytest.mark.parametrize("field", ["summary", "why"])
def test_verbatim_copy_note_says_copied_and_paraphrase_names_the_field_and_never_quotes(
        tmp_path: Path, field: str) -> None:
    t, _c, _out = run(tmp_path, {A: [copying(field=field), reply()]}, [body_a()])
    note = note_of(t, A)
    assert_clean_note(note)
    assert re.search(rf"\b{field}\b", note), f"the note names the field that copied ({field})"


def test_verbatim_copy_note_never_holds_the_copied_words_even_with_whitespace_and_punctuation(
        tmp_path: Path) -> None:
    copied = run_of(PAGE_A, 30, sep="  \n ")
    t, _c, _out = run(tmp_path, {A: [reply(reply_data(summary_text=with_copy(copied))), reply()]}, [body_a()])
    note = note_of(t, A)
    assert_clean_note(note)
    assert not any(w in note for w in PAGE_A[30:50])


def test_verbatim_copy_and_length_break_give_one_combined_note(tmp_path: Path) -> None:
    long_copy = with_copy(run_of(PAGE_A, 30), filler=55)  # 75 words: over 70 and a copy
    t, c, _out = run(tmp_path, {A: [reply(reply_data(summary_text=long_copy)), reply()]}, [body_a()])
    note = note_of(t, A)
    assert_clean_note(note, COMBINED_NOTE_MAX_WORDS)
    assert re.search(r"\bsummary\b", note)
    for n in (75, 50, 70):
        assert has_number(note, n), f"the length part gives {n}"
    assert A in kept(c)


# --- attempt 2 copies: dropped, the rest publishes ---------------------------------------------------


def test_verbatim_copy_twice_is_dropped_with_summary_failed_naming_verbatim(
        tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    t, c, out = run(tmp_path, {A: [copying(), copying(start=40)], B: [reply()]}, [body_a(), body_b()])
    assert len(sends(t, A)) == 2, "retried once, never a third time"
    (line,) = failed_lines(c)
    assert line["id"] == A and line["kept"] is False and line["stage"] == "summarise"
    assert line["reason"].startswith(f"summarise call summarise-{A} failed twice: ")
    assert "verbatim" in line["reason"].lower()
    assert not any(w in line["reason"] for w in PAGE_WORDS)
    assert A not in kept(c), "no summary.jsonl line for the dropped story"
    assert [s.story_id for s in out.summaries] == [B], "the rest of the edition goes on"
    for r in caplog.records:
        assert not any(w in r.getMessage() for w in PAGE_WORDS), "a log line quotes page words"


def test_length_note_then_verbatim_copy_on_retry_is_dropped_naming_verbatim(tmp_path: Path) -> None:
    t, c, _out = run(tmp_path, {A: [reply(reply_data(summary_text=words(49))), copying()]}, [body_a()])
    assert len(sends(t, A)) == 2
    lines = failed_lines(c)
    assert len(lines) == 1, "a verbatim copy at attempt 2 drops the story"
    assert "verbatim" in lines[0]["reason"].lower()
    assert A not in kept(c)


# --- what is not a copy (each with a copying control story B) ---------------------------------------


def test_verbatim_19_word_run_is_not_a_copy(tmp_path: Path) -> None:
    short = with_copy(run_of(PAGE_A, 30, W - 1), filler=41)
    t, c, _out = run(tmp_path, {A: [reply(reply_data(summary_text=short))], **CONTROL}, [body_a(), body_b()])
    assert len(sends(t, A)) == 1, "a 19-word run is not a copy: no retry"
    assert kept(c)[A]["summary"] == short
    assert_control_retried(t, c)


def test_verbatim_run_spanning_two_sources_is_not_a_copy(tmp_path: Path) -> None:
    a = mkbody(A, [page(PAGE_A[:40], "a", 0), page(PAGE_A[40:], "a", 1)])
    spanning = with_copy(run_of(PAGE_A, 30))  # 10 words from the end of source 0, 10 from source 1
    t, c, _out = run(tmp_path, {A: [reply(reply_data(summary_text=spanning))], **CONTROL}, [a, body_b()])
    assert len(sends(t, A)) == 1, "each source is windowed on its own, as in the datawriter"
    assert A in kept(c)
    assert_control_retried(t, c)


def test_verbatim_case_change_is_not_a_copy(tmp_path: Path) -> None:
    changed = list(PAGE_A[30:50])
    changed[9] = changed[9].upper()
    t, c, _out = run(tmp_path, {A: [reply(reply_data(summary_text=with_copy(" ".join(changed))))], **CONTROL},
                     [body_a(), body_b()])
    assert len(sends(t, A)) == 1, "the match is verbatim: case is kept"
    assert A in kept(c)
    assert_control_retried(t, c)


def test_verbatim_copy_of_another_storys_page_is_a_copy(tmp_path: Path) -> None:
    t, c, _out = run(tmp_path, {A: [copying(PAGE_B, 50), reply()], B: [reply()]}, [body_a(), body_b()])
    assert len(sends(t, A)) == 2, "page windows span every body, as the datawriter's full_text.json does"
    assert A in kept(c)


def test_verbatim_thin_story_nulled_why_is_not_checked(tmp_path: Path) -> None:
    thin = mkbody(A, [page(PAGE_A[:45], "a")])
    t, c, _out = run(tmp_path, {A: [copying(field="why", start=10)], **CONTROL}, [thin, body_b()])
    assert len(sends(t, A)) == 1, "a thin story's why is stored as null, so it is not checked"
    assert kept(c)[A]["why"] is None
    assert_control_retried(t, c)


# --- RSS windows are exempt, exactly as in the datawriter --------------------------------------------


def test_verbatim_rss_standfirst_in_the_body_is_exempt(tmp_path: Path) -> None:
    a = body_a(rss(PAGE_A[:25], "a"))  # the page repeats its own RSS standfirst
    t, c, _out = run(tmp_path, {A: [copying(start=0)], **CONTROL}, [a, body_b()])
    assert len(sends(t, A)) == 1, "a run that is also RSS text is exempt"
    assert A in kept(c)
    assert_control_retried(t, c)


def test_verbatim_rss_standfirst_plus_one_more_page_word_is_a_copy(tmp_path: Path) -> None:
    a = body_a(rss(PAGE_A[:25], "a"))
    plus_one = with_copy(run_of(PAGE_A, 5, W + 1), filler=39)  # PAGE_A[5:26]: the last window is page only
    t, c, _out = run(tmp_path, {A: [reply(reply_data(summary_text=plus_one)), reply()]}, [a])
    assert len(sends(t, A)) == 2
    assert_clean_note(note_of(t, A))


def test_verbatim_rss_only_story_is_exempt(tmp_path: Path) -> None:
    rss_only = mkbody(A, [rss(PAGE_A, "a", 0)], from_rss=True)
    t, c, _out = run(tmp_path, {A: [copying(start=30)], **CONTROL}, [rss_only, body_b()])
    assert len(sends(t, A)) == 1, "a story whose every source is RSS text adds no page windows"
    assert A in kept(c)
    assert_control_retried(t, c)


def write_fetch(c: RunContext, description: str) -> None:
    item = FeedItem(source="Wire 0", url=url("a"), title="Harbour lantern vote", description=description,
                    published_at=datetime(2026, 12, 11, 4, 0, tzinfo=IST))
    path = c.out_dir / "state" / "fetch.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(FetchOutput(items=[item]).model_dump_json(), encoding="utf-8")


def test_verbatim_fetch_json_description_is_exempt(tmp_path: Path) -> None:
    c = ctx(tmp_path)
    write_fetch(c, " ".join(PAGE_A[:25]))
    t, c, _out = run(tmp_path, {A: [copying(start=0)], **CONTROL}, [body_a(), body_b()], c=c)
    assert len(sends(t, A)) == 1, "RSS text in state/fetch.json is exempt, as in the datawriter"
    assert A in kept(c)
    assert_control_retried(t, c)


def test_verbatim_unparseable_fetch_json_adds_no_exemption(tmp_path: Path) -> None:
    c = ctx(tmp_path)
    path = c.out_dir / "state" / "fetch.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json " + " ".join(PAGE_A[:25]), encoding="utf-8")
    t, c, _out = run(tmp_path, {A: [copying(start=0), reply()]}, [body_a()], c=c)
    assert len(sends(t, A)) == 2, "an unparseable fetch.json makes the check stricter, never looser"


# --- end to end: the run publishes and the datawriter accepts the commit -----------------------------


def write_sources(tmp_path: Path) -> Path:
    path = tmp_path / "sources.yaml"
    path.write_text("feeds:\n" + "".join(f'  - {{name: Wire {i}, topic: india, url: "https://{h}/feed.xml"}}\n'
                                         for i, h in enumerate((HOST, HOST2))), encoding="utf-8")
    return path


@pytest.fixture
def data_repo(repo: Repo) -> Repo:  # noqa: F811  (the imported fixture, by name)
    return repo


def e2e(tmp_path: Path, repo: Repo, script: Mapping[str, Sequence[Any]]) -> tuple[FakeTransport, RunContext, Any]:
    out = repo.checkout / "runs" / TODAY / "v1"
    c = ctx(tmp_path, out).model_copy(update={"sources_file": write_sources(tmp_path)})
    bodies = FullTextOutput(bodies=[body_a(rss(PAGE_A[:25], "a")), body_b()])
    stories = [sel(A, "a"), sel(B, "b")]
    # The job's own files for this run: fetch (RSS), select, and the full-text artifact.
    write_fetch(c, " ".join(PAGE_B[:25]))
    (out / "state" / "select.json").write_text(SelectOutput(stories=stories).model_dump_json(), encoding="utf-8")
    repo.write_artifact(TODAY, 1, bodies.model_dump_json(indent=2).encode())

    t = FakeTransport({f"summarise-{k}": list(v) for k, v in script.items()})
    summaries = summarise.run(c, SelectOutput(stories=stories), bodies,
                              ThinOutput(kept=[A, B], thin=[]), meter=meter(c, t))
    publish_ctx = c.model_copy(update={"editions_dir": repo.checkout / "editions"})
    validated = stages.validate(publish_ctx, SelectOutput(stories=stories), summaries)
    assert validated.errors == [], "the edition validates"
    published = stages.publish(publish_ctx, validated)
    assert published.path is not None and published.path.exists(), "the edition publishes"
    return t, c, validated


def push(repo: Repo) -> dw.WriteResult:
    try:
        result = dw.commit_and_push(repo.checkout, repo.artifacts, "data: run 2026-12-11 v1", dw.subprocess_runner)
    except dw.ArticleTextFound as e:  # exit 4: the go-live blocker
        pytest.fail(f"datawriter refused the commit as article text (exit 4): {e}")
    assert result.sha is not None and result.sha == repo.remote_tip()
    return result


def test_verbatim_e2e_copy_twice_drops_the_story_and_datawriter_accepts_the_commit(
        tmp_path: Path, data_repo: Repo) -> None:
    repo = data_repo
    t, c, validated = e2e(tmp_path, repo, {A: [copying(), copying()], B: [reply()]})
    assert len(sends(t, A)) == 2
    assert [s["id"] for s in validated.edition["stories"]] == [B], "the edition goes out without the copy"
    result = push(repo)
    assert f"editions/{TODAY}.v1.json" in result.paths
    assert f"runs/{TODAY}/v1/summary.jsonl" in result.paths
    remote = json.loads(repo.remote_blob(f"editions/{TODAY}.v1.json"))
    assert [s["id"] for s in remote["stories"]] == [B]


def test_verbatim_e2e_copy_then_clean_retry_publishes_both_and_datawriter_accepts(
        tmp_path: Path, data_repo: Repo) -> None:
    repo = data_repo
    t, c, validated = e2e(tmp_path, repo, {A: [copying(), reply()], B: [copying(PAGE_B, 30), reply()]})
    assert len(sends(t, A)) == 2 and len(sends(t, B)) == 2
    assert sorted(s["id"] for s in validated.edition["stories"]) == sorted([A, B])
    result = push(repo)
    assert f"editions/{TODAY}.v1.json" in result.paths

