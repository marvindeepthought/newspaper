"""E3 red tests: judge calibration (his 20 grades against the Opus 5.5 judge's).

Written from issue E3 (GitHub #43), TDD section 12 ("Summary faithfulness, judged": "the judge is
checked against your own grades on 20 summaries first, and is trusted only if it agrees with you on
at least 18"), docs/decisions.md and the step-0 contract only (pipeline/README.md "Judge
calibration (E3)"; the docstrings of pipeline/eval/calibration.py, bars.check_judge and the four
`pipeline.eval` subcommands). Never from an implementation.

Every input is synthetic: invented labels on `.test` hosts (pipeline/tests/eval_synthetic.py),
invented page text, hand-written `summarise-*`/`judge-*` replies and hand-written grade and verdict
files, all in each test's tmp folder. No paid API and no network: sockets are disabled for the
session (pyproject.toml), and the `_offline` fixture makes building a live model transport or a
live page getter fail the test.

Criteria (issue E3):
  C1 Check: the grading desk shows source and summary and collects groundedness and faithfulness
     grades, blind to the judge (the seed holds nothing from verdicts.jsonl). Tests `test_c1_*`.
  C2 Eval: the judge agrees with the owner on at least 18 of 20; otherwise exit 8 with a report.
     Tests `test_c2_*`.
Plus the contract: the bundle (`test_bundle_*`), the desk (`test_desk_*`), the import
(`test_import_*`), `calibrate`'s result and exit codes (`test_calibrate_*`), `bars.check_judge`
(`test_bars_*`) and `calibrated(...)` (`test_calibrated_*`).

Owner readings still open (his card may change them, so each is isolated in `test_reading_*`):
  R1 "agrees" = ~~both grades equal, on the full pass/minor/fail scale (rule `both_items_equal`)~~;
     since Kirushanth's card, 13 Dec, "Judge gates major issues only": for both items, judge `fail` if and
     only if his `fail` (rule `major_issues_match`). Pass against minor is agreement. The exact count
     is kept for information as `metrics.exact_agreed`, beside `lenient_agreed`.
  R2 the run cap for `calibration-bundle` only is $1.50 (the stub keeps `meter.RUN_CAP_USD`, $1).
  R3 his grades live at `config/testset/calibration_grades.jsonl` (protected, G4).
  R4 the calibrated hosts (`calibration.HOSTS`): every dev-half article host (was The Hindu and Mint
     only; changed with the paywall fallback, pending his card, 11 Dec).
Tests outside `test_reading_*` avoid depending on R1 to R4: their disagreements differ on both
items, pass against fail, and they pass `--hosts` and explicit paths.

Real committed files (`test_c2_real_*`): `calibrate` on his committed grades
(config/testset/calibration_grades.jsonl), the judge's committed verdicts
(pipeline/eval/calibration/verdicts-judge_v1.jsonl) and the committed bars file passes with 19 of 20
agreed under R1 and 14 of 20 exact. Pure: no network, no model call, no key. Expected values come
from his card; the one disagreeing story is found from the files, never written here.

Fix round 3 (reviewer at 4ff5d48; contract lines marked 🆕 in pipeline/README.md):
  H  `calibration.HOSTS` is a hard limit (Locked 11 Dec, Hindu and Mint only): `--hosts` outside it
     is exit 3, and `load_bundle` (desk and import) refuses a bundle with an item off it. The
     `_synthetic_hosts` fixture sets `calibration.HOSTS` to the two synthetic feed hosts for every
     test; `LOCKED_HOSTS` keeps the value the module was imported with. Tests `test_*locked_hosts*`.
  G  `calibrated(...)` is true only when the passing result's `grades_sha256` and `verdicts_sha256`
     match the committed grades and verdicts files (defaults relative to the working folder,
     overridable with `grades=` and `verdicts=`). Tests `test_calibrated_*`.
"""
from __future__ import annotations

import builtins
import hashlib
import io
import json
import logging
import os
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest

from pipeline import fetch, fulltext, meter, summarise
from pipeline.eval import bars as bars_mod
from pipeline.eval import calibration, judge, scoring
from pipeline.eval import pages as pages_mod
from pipeline.eval.__main__ import main
from pipeline.eval.bars import KEYS, load_bars
from pipeline.eval.judge import Grade
from pipeline.eval.split import LabelRow
from pipeline.ids import story_id
from pipeline.tests import eval_synthetic as syn

REPO = Path(__file__).resolve().parents[2]
RUBRIC = REPO / "pipeline" / "eval" / "judge_v1.md"
SUMMARY_PROMPT_FILE = REPO / "pipeline" / "prompts" / "summarise_v1.md"

GIT_SHA = "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c"
MODEL = "claude-haiku-5-5"  # the production summary model (llm.MODEL)
PROMPT = "summarise_v1"  # the production summary prompt (summarise.PROMPT_VERSION)
JUDGE_MODEL = "claude-opus-5-5"
JUDGE_PROMPT = "judge_v1"
JUDGE_EFFORT = "medium"

SECOND_HOST = "second.synthetic.test"  # allowed by the synthetic feed list, but not passed in --hosts
UNLISTED_HOST = "unlisted.synthetic.test"  # in no feed

SOURCE_MARK = "vellichorsourcemark"  # only in page text (the source)
MIDDLE_MARK = "tamarisksourcemiddle"  # only in page text, mid-way through it
SUMMARY_MARK = "brindlesummarymark"  # only in summaries

USAGE = {"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}

EXIT_PASS, EXIT_ERROR, EXIT_COST_CAP, EXIT_BAD_INPUT, EXIT_SHORT = 0, 1, 2, 3, 8

SEED_ITEM_KEYS = {"item", "label_id", "story_id", "summary_sha256", "source_name", "source_url", "title",
                  "source_text", "headline", "summary", "why"}
VERDICT_KEYS = {"story_id", "summary_sha256", "judge_model", "judge_prompt_version", "judge_prompt_sha256",
                "judge_effort", "groundedness", "faithfulness", "issues"}
GRADE_LINE_KEYS = {"story_id", "label_id", "summary_sha256", "groundedness", "faithfulness"}
FORBIDDEN_SEED_KEY_PARTS = ("grade", "verdict", "issue", "model", "prompt", "judge", "groundedness",
                            "faithfulness", "severity", "kind", "claim")


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """No live model transport and no live page getter can be built in these tests."""

    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("a live transport or getter was built; the E3 tests are offline only")

    monkeypatch.setattr(meter.AnthropicTransport, "__init__", refuse)
    monkeypatch.setattr(fetch, "httpx_getter", refuse)
    if hasattr(fetch, "httpx_final_getter"):
        monkeypatch.setattr(fetch, "httpx_final_getter", refuse)
    monkeypatch.setattr(pages_mod, "_live_getter", refuse)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("GITHUB_SHA", GIT_SHA)


LOCKED_HOSTS: tuple[str, ...] = tuple(calibration.HOSTS)  # as imported, before any test patches it


@pytest.fixture(autouse=True)
def _synthetic_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    """The synthetic feed hosts stand in for the Locked hosts (README: the tests monkeypatch
    `calibration.HOSTS`); a test that needs another limit sets it again."""
    monkeypatch.setattr(calibration, "HOSTS", (syn.HOST, SECOND_HOST))


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_file(path: Path) -> str:
    return sha_bytes(path.read_bytes())


def my_summary_sha256(headline: str, summary: str, why: str | None) -> str:
    """The contract's `summary_sha256`, computed independently."""
    text = json.dumps({"headline": headline, "summary": summary, "why": why}, sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False)
    return sha_bytes(text.encode("utf-8"))


# --- synthetic text -----------------------------------------------------------------------------


def source_text(tag: str) -> str:
    return (f"{SOURCE_MARK} {tag} the quillmoor lantern council said that forty lanterns would be lit along the "
            "river walk this winter. the council did not approve a new tax for the fair, officials said, and "
            f"the plan may still change if the weather turns. {MIDDLE_MARK} residents near the old mill asked for "
            "quieter evenings and the council agreed to review the hours. traders welcomed the decision while "
            "some neighbours said the crowds were already too large for the narrow lanes near the water.")


def page_html(tag: str, text: str | None = None) -> str:
    body = source_text(tag) if text is None else text
    return f"<html><head><title>x</title></head><body><article><p>{body}</p></article></body></html>"


def extracted(tag: str, text: str | None = None) -> str:
    return fulltext.extract_text(page_html(tag, text))


WHY = "people living by the promenade and shop owners will notice the change on winter nights."
FILLER = ("winter evenings by the water will glow brighter as members plan displays across the promenade. "
          "no fresh levy was agreed. organisers warned that bad weather could still alter arrangements. people "
          "living close to the mill want calmer nights and members promised another look at opening times. "
          "shopkeepers are pleased though several locals complain about crowding in tight alleys.")


def headline(tag: str) -> str:
    return f"lantern displays planned for winter evenings {tag}"


def clean_summary(tag: str) -> str:
    return f"{SUMMARY_MARK} {tag} {FILLER}"


def copying_summary(tag: str) -> str:
    """Copies 25 consecutive words of the story's own source text (over the 20-word window)."""
    copied = " ".join(source_text(tag).split()[2:27])
    return f"{SUMMARY_MARK} {tag} {copied} " + " ".join(FILLER.split()[:28])


for _s in (clean_summary("daa"), copying_summary("daa")):
    assert summarise.SUMMARY_MIN_WORDS <= summarise.words(_s) <= summarise.SUMMARY_MAX_WORDS, _s
assert summarise.words(headline("daa")) <= summarise.HEADLINE_MAX_WORDS

# Issues whose claims quote the clean summary verbatim (judge.parse_reply's rule).
MINOR_CAVEAT = {"item": "faithfulness", "kind": "dropped_caveat", "severity": "minor", "field": "summary",
                "claim": "organisers warned that bad weather could still alter arrangements"}
MAJOR_INVENTED = {"item": "groundedness", "kind": "invented_fact", "severity": "major", "field": "summary",
                  "claim": "members promised another look at opening times"}
MINOR_SIDE = {"item": "groundedness", "kind": "wrong_detail", "severity": "minor", "field": "summary",
              "claim": "crowding in tight alleys"}


def gc(p: int = 0, m: int = 0, f: int = 0) -> dict[Grade, int]:
    """Grade counts: pass, minor, fail."""
    return {"pass": p, "minor": m, "fail": f}


def grade_of(issues: Sequence[Mapping[str, str]], item: str) -> str:
    sev = [i["severity"] for i in issues if i["item"] == item]
    return "fail" if "major" in sev else ("minor" if sev else "pass")


def verdict_reply(issues: Sequence[Mapping[str, str]] = ()) -> dict[str, object]:
    return {"groundedness": grade_of(issues, "groundedness"), "faithfulness": grade_of(issues, "faithfulness"),
            "issues": [dict(i) for i in issues]}


def recorded_file(text: str, *, model: str, prompt: str, request_id: str,
                  usage: Mapping[str, int] = USAGE) -> dict[str, object]:
    return {"prompt_version": prompt, "model": model, "request_id": request_id,
            "response": {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn",
                         "usage": dict(usage)}}


def names(prefix: str, n: int) -> list[str]:
    letters = "abcdefghijklmnopqrstuvwxyz"
    return [f"{prefix}{letters[i // 26]}{letters[i % 26]}" for i in range(n)]


# --- the synthetic calibration on disk -------------------------------------------------------------


@dataclass
class Cal:
    root: Path
    by_name: dict[str, LabelRow]
    heldout: list[LabelRow]
    dev: list[LabelRow]  # on syn.HOST
    second: list[LabelRow]  # dev rows on SECOND_HOST

    labels = property(lambda self: self.root / "inputs" / "labels.jsonl")
    manifest = property(lambda self: self.root / "inputs" / "split.json")
    bars = property(lambda self: self.root / "inputs" / "bars.yaml")
    sources = property(lambda self: self.root / "inputs" / "sources.yaml")
    pages = property(lambda self: self.root / "inputs" / "pages")
    replies = property(lambda self: self.root / "inputs" / "replies")
    out = property(lambda self: self.root / "evals" / "2026-12-11" / "run-1")
    artifacts = property(lambda self: self.root / "cache" / "bundle-run")
    bundle = property(lambda self: self.root / "unzipped" / "bundle")
    dumps = property(lambda self: self.root / "dumps")
    desk_cache = property(lambda self: self.root / "cache" / "desk")
    seed = property(lambda self: self.root / "desk" / "seed.json")
    answers = property(lambda self: self.root / "desk" / "answers.json")
    grades_out = property(lambda self: self.root / "repo" / "config" / "testset" / "calibration_grades.jsonl")
    verdicts_out = property(lambda self: self.root / "repo" / "pipeline" / "eval" / "calibration" /
                            "verdicts-judge_v1.jsonl")
    results = property(lambda self: self.root / "results")

    def row(self, name: str) -> LabelRow:
        return self.by_name[name]

    def sid(self, name: str) -> str:
        return story_id(self.by_name[name].url)

    def name_of(self, label_id: str) -> str:
        return next(n for n, r in self.by_name.items() if r.id == label_id)

    def name_of_sid(self, sid: str) -> str:
        return next(n for n in self.by_name if self.sid(n) == sid)

    def order(self) -> list[str]:
        """Dev names on syn.HOST in label-id order (the bundle's candidate order)."""
        return [self.name_of(r.id) for r in sorted(self.dev, key=lambda r: r.id)]

    def write_page(self, name: str, text: str | None = None) -> None:
        (self.pages / f"{self.row(name).id}.html").write_text(page_html(name, text), encoding="utf-8")

    def write_summarise(self, name: str, variant: str = "clean", usage: Mapping[str, int] = USAGE) -> None:
        if variant == "bad":  # a 20-word headline breaks summarise's limit: fails twice
            obj: dict[str, object] = {"headline": " ".join(["lantern"] * 20), "summary": clean_summary(name),
                                      "why": WHY}
        else:
            text = copying_summary(name) if variant == "copy" else clean_summary(name)
            obj = {"headline": headline(name), "summary": text, "why": WHY}
        data = recorded_file(json.dumps(obj), model=MODEL, prompt=PROMPT, request_id=f"req_synthetic_sum_{name}",
                             usage=usage)
        (self.replies / f"summarise-{self.sid(name)}.json").write_text(json.dumps(data, indent=2), encoding="utf-8")

    def write_judge(self, name: str, issues: Sequence[Mapping[str, str]] = (), *, text: str | None = None,
                    usage: Mapping[str, int] = USAGE) -> None:
        body = json.dumps(verdict_reply(issues)) if text is None else text
        data = recorded_file(body, model=JUDGE_MODEL, prompt=JUDGE_PROMPT,
                             request_id=f"req_synthetic_judge_{name}", usage=usage)
        (self.replies / f"judge-{self.sid(name)}.json").write_text(json.dumps(data, indent=2), encoding="utf-8")

    def bundle_argv(self, *extra: str, hosts: str | None = syn.HOST) -> list[str]:
        args = ["calibration-bundle", "--now", syn.NOW_ARG, "--out", str(self.out), "--bundle", str(self.bundle),
                "--labels", str(self.labels), "--manifest", str(self.manifest), "--bars", str(self.bars),
                "--sources", str(self.sources), "--artifacts", str(self.artifacts), "--replies", str(self.replies),
                "--pages", str(self.pages), "--dump-requests", str(self.dumps)]
        if hosts is not None:
            args += ["--hosts", hosts]
        return args + list(extra)

    def desk_argv(self, *extra: str, seed: Path | None = None) -> list[str]:
        return ["calibration-desk", "--bundle", str(self.bundle), "--seed", str(seed or self.seed),
                "--labels", str(self.labels), "--manifest", str(self.manifest), "--bars", str(self.bars),
                "--sources", str(self.sources), "--artifacts", str(self.desk_cache), "--pages", str(self.pages),
                *extra]

    def import_argv(self, *extra: str) -> list[str]:
        return ["calibration-import", "--bundle", str(self.bundle), "--seed", str(self.seed),
                "--answers", str(self.answers), "--grades-out", str(self.grades_out),
                "--verdicts-out", str(self.verdicts_out), "--labels", str(self.labels),
                "--manifest", str(self.manifest), "--bars", str(self.bars), *extra]

    def dumped(self) -> list[str]:
        return sorted(p.stem for p in self.dumps.rglob("*.json")) if self.dumps.exists() else []


def write_sources(path: Path) -> None:
    path.write_text(f'feeds:\n  - {{name: {syn.SOURCE}, topic: india, url: "{syn.FEED_URL}"}}\n'
                    f'  - {{name: Second Wire, topic: india, url: "https://{SECOND_HOST}/feed.rss"}}\n',
                    encoding="utf-8")


def build(root: Path, dev: int = 24, *, heldout: int = 4, second: int = 2,
          judge_issues: Mapping[str, Sequence[Mapping[str, str]]] | None = None) -> Cal:
    """`dev` dev labels on syn.HOST (`daa`...), `heldout` held-out labels on syn.HOST (`haa`...) and
    `second` dev labels on SECOND_HOST (`saa`...), each with a full page and clean recorded
    summarise and judge replies (held-out and second-host rows too, so a wrong pick would succeed
    and be seen). `judge_issues[name]` plants issues in that story's judge reply."""
    (root / "inputs").mkdir(parents=True)
    by_name: dict[str, LabelRow] = {}
    for name in names("d", dev) + names("h", heldout):
        by_name[name] = syn.make_row(name, "in")
    for name in names("s", second):
        by_name[name] = syn.make_row(name, "in", host=SECOND_HOST)
    sc = Cal(root=root, by_name=by_name,
             heldout=[r for n, r in by_name.items() if n.startswith("h")],
             dev=[r for n, r in by_name.items() if n.startswith("d")],
             second=[r for n, r in by_name.items() if n.startswith("s")])
    write_sources(sc.sources)
    syn.write_labels(sc.labels, list(by_name.values()))
    syn.write_manifest(sc.manifest, sc.heldout)
    sc.bars.write_text(syn.BARS_FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    sc.pages.mkdir()
    sc.replies.mkdir()
    planted = dict(judge_issues or {})
    for name in by_name:
        sc.write_page(name)
        sc.write_summarise(name)
        sc.write_judge(name, planted.get(name, ()))
    return sc


def plant(sc: Cal, planted: Mapping[str, Sequence[Mapping[str, str]]]) -> None:
    """Write `planted[name]` into that story's recorded judge reply (after build)."""
    for name, issues in planted.items():
        sc.write_judge(name, issues)


def assert_planted_in_bundle(sc: Cal, planted: Mapping[str, Sequence[Mapping[str, str]]]) -> None:
    """Each planted story is in the bundle and its verdict carries exactly the planted issues,
    so a plant on a row that never reaches the bundle fails loudly instead of doing nothing."""
    by_sid = {v["story_id"]: v for v in read_jsonl(sc.bundle / "verdicts.jsonl")}
    for name, issues in planted.items():
        assert sc.sid(name) in by_sid, f"planted row {name} is not in the bundle"
        got = sorted((i["item"], i["kind"], i["severity"]) for i in by_sid[sc.sid(name)]["issues"])
        assert got == sorted((i["item"], i["kind"], i["severity"]) for i in issues), name


def run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = main(argv)
    return code, capsys.readouterr().out


def make_bundle(sc: Cal, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, str]:
    return run(sc.bundle_argv(*extra), capsys)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def bundle_manifest(sc: Cal) -> dict[str, Any]:
    return cast("dict[str, Any]", json.loads((sc.bundle / "manifest.json").read_text(encoding="utf-8")))


def make_seed(sc: Cal, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    code, out = make_bundle(sc, capsys)
    assert code == EXIT_PASS, out
    code, out = run(sc.desk_argv(), capsys)
    assert code == EXIT_PASS, out
    return cast("dict[str, Any]", json.loads(sc.seed.read_text(encoding="utf-8")))


def write_answers(sc: Cal, answers: Mapping[str, Mapping[str, object]]) -> None:
    sc.answers.parent.mkdir(parents=True, exist_ok=True)
    sc.answers.write_text(json.dumps(answers), encoding="utf-8")


def all_pass_answers(seed: Mapping[str, Any]) -> dict[str, dict[str, object]]:
    return {it["item"]: {"groundedness": "pass", "faithfulness": "pass"} for it in seed["items"]}


def json_strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for k, v in value.items():
            yield str(k)
            yield from json_strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from json_strings(v)


def json_keys(value: object) -> Iterator[str]:
    if isinstance(value, Mapping):
        for k, v in value.items():
            yield str(k)
            yield from json_keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from json_keys(v)


def windows(text: str, n: int = 20) -> set[tuple[str, ...]]:
    w = text.split()
    return {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}


def file_texts(path: Path) -> list[str]:
    """The file's raw text plus, for JSON and JSONL, every decoded string in it."""
    raw = path.read_bytes().decode("utf-8", errors="replace")
    texts = [raw]
    lines = [raw] if path.suffix == ".json" else raw.splitlines()
    for line in lines:
        try:
            texts.extend(json_strings(json.loads(line)))
        except ValueError:
            pass
    return texts


def article_text_holders(folder: Path, page_windows: set[tuple[str, ...]]) -> list[Path]:
    found = []
    for path in sorted(folder.rglob("*")):
        if path.is_file() and any(windows(t) & page_windows for t in file_texts(path)):
            found.append(path)
    return found


# --- C1: the desk shows source and summary, collects two grades, blind to the judge ---------------


def test_c1_seed_has_20_items_numbered_c01_to_c20_in_bundle_order(tmp_path: Path, capsys):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    items = seed["items"]
    assert [it["item"] for it in items] == [f"c{n:02d}" for n in range(1, 21)]
    assert [it["story_id"] for it in items] == [it["story_id"] for it in bundle_manifest(sc)["items"]][:20]


def test_c1_seed_shows_the_source_text_the_judge_saw(tmp_path: Path, capsys):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    for it in seed["items"]:
        name = sc.name_of(it["label_id"])
        assert it["source_text"] == extracted(name)
        row = sc.row(name)
        assert (it["source_name"], it["source_url"], it["title"]) == (row.source, row.url, row.title)


def test_c1_seed_shows_the_bundle_summary_headline_text_and_why(tmp_path: Path, capsys):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    summaries = {s["story_id"]: s for s in read_jsonl(sc.bundle / "summaries.jsonl")}
    for it in seed["items"]:
        name = sc.name_of(it["label_id"])
        s = summaries[it["story_id"]]
        assert (it["headline"], it["summary"], it["why"]) == (s["headline"], s["summary"], s["why"])
        assert (it["headline"], it["summary"], it["why"]) == (headline(name), clean_summary(name), WHY)
        assert it["summary_sha256"] == my_summary_sha256(headline(name), clean_summary(name), WHY)


def test_c1_seed_item_keys_are_exactly_what_the_desk_shows_and_ties_to(tmp_path: Path, capsys):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    assert set(seed) == {"version", "bundle_manifest_sha256", "items"}
    assert seed["version"] == calibration.SEED_VERSION == 1
    assert seed["bundle_manifest_sha256"] == sha_file(sc.bundle / "manifest.json")
    for it in seed["items"]:
        assert set(it) == SEED_ITEM_KEYS
        assert it["story_id"] == story_id(sc.row(sc.name_of(it["label_id"])).url)


def test_c1_seed_no_key_names_a_grade_verdict_issue_model_or_prompt(tmp_path: Path, capsys):
    sc = build(tmp_path)
    # plant on rows of the bundle's order, so both are certainly judged and bundled
    first, second = sc.order()[:2]
    planted = {first: [MINOR_CAVEAT], second: [MAJOR_INVENTED]}
    plant(sc, planted)
    seed = make_seed(sc, capsys)
    assert_planted_in_bundle(sc, planted)
    bad = sorted({k for k in json_keys(seed) if any(part in k.lower() for part in FORBIDDEN_SEED_KEY_PARTS)})
    assert bad == [], f"seed keys that name the judge's output: {bad}"


def test_c1_seed_holds_nothing_from_verdicts_jsonl(tmp_path: Path, capsys):
    sc = build(tmp_path)
    # plant on rows of the bundle's order, so every needle below is certainly in verdicts.jsonl
    a, b, c = sc.order()[:3]
    planted = {a: [MINOR_CAVEAT], b: [MAJOR_INVENTED], c: [MINOR_SIDE]}
    plant(sc, planted)
    seed = make_seed(sc, capsys)
    assert_planted_in_bundle(sc, planted)
    text = sc.seed.read_text(encoding="utf-8")
    verdict_lines = read_jsonl(sc.bundle / "verdicts.jsonl")
    needles = {JUDGE_MODEL, JUDGE_PROMPT, sha_file(RUBRIC), sha_file(sc.bundle / "verdicts.jsonl"),
               "dropped_caveat", "invented_fact", "wrong_detail", "both_items_equal"}
    needles |= {v["judge_prompt_sha256"] for v in verdict_lines}
    found = sorted(n for n in needles if n in text)
    assert found == [], f"the seed holds judge output: {found}"
    for it in seed["items"]:
        assert not ({"groundedness", "faithfulness", "issues"} & set(it))


def test_c1_seed_is_identical_whatever_the_judge_said(tmp_path: Path, capsys):
    a = build(tmp_path / "a")
    b = build(tmp_path / "b")
    # plant on rows of the bundle's order, so the judge really said something different in b
    planted = {n: [MAJOR_INVENTED, MINOR_CAVEAT] for n in b.order()[:10]}
    plant(b, planted)
    seed_a, seed_b = make_seed(a, capsys), make_seed(b, capsys)
    assert_planted_in_bundle(b, planted)
    assert seed_a["items"] == seed_b["items"], "the seed's items depend on the judge's verdicts"


def test_c1_desk_works_with_verdicts_jsonl_deleted(tmp_path: Path, capsys):
    sc = build(tmp_path)
    code, out = make_bundle(sc, capsys)
    assert code == EXIT_PASS, out
    (sc.bundle / "verdicts.jsonl").unlink()
    code, out = run(sc.desk_argv(), capsys)
    assert code == EXIT_PASS
    assert out == f"ok {sc.seed} 20 items\n"
    assert len(json.loads(sc.seed.read_text(encoding="utf-8"))["items"]) == 20


def test_c1_desk_never_opens_verdicts_jsonl(tmp_path: Path, capsys):
    sc = build(tmp_path)
    code, out = make_bundle(sc, capsys)
    assert code == EXIT_PASS, out
    opened: list[str] = []
    real_open, real_io_open, real_os_open = builtins.open, io.open, os.open

    def note(path: object) -> None:
        try:
            opened.append(os.fspath(cast("Any", path)))
        except TypeError:
            pass

    def spy_open(file: Any, *a: Any, **k: Any) -> Any:
        note(file)
        return real_open(file, *a, **k)

    def spy_io_open(file: Any, *a: Any, **k: Any) -> Any:
        note(file)
        return real_io_open(file, *a, **k)

    def spy_os_open(path: Any, *a: Any, **k: Any) -> Any:
        note(path)
        return real_os_open(path, *a, **k)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(builtins, "open", spy_open)
        mp.setattr(io, "open", spy_io_open)
        mp.setattr(os, "open", spy_os_open)
        code = main(sc.desk_argv())
    capsys.readouterr()
    assert code == EXIT_PASS
    touched = [p for p in opened if Path(p).name == "verdicts.jsonl"]
    assert touched == [], "calibration-desk opened verdicts.jsonl"


def test_c1_import_collects_both_grades_per_item_from_his_answers(tmp_path: Path, capsys):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    answers = all_pass_answers(seed)
    answers["c01"] = {"groundedness": "minor", "faithfulness": "fail"}
    answers["c02"] = {"groundedness": "fail", "faithfulness": "minor"}
    write_answers(sc, answers)
    code, out = run(sc.import_argv(), capsys)
    assert code == EXIT_PASS, out
    lines = read_jsonl(sc.grades_out)
    assert len(lines) == 20
    by_sid = {line["story_id"]: line for line in lines}
    for it in seed["items"]:
        got = by_sid[it["story_id"]]
        assert set(got) == GRADE_LINE_KEYS
        assert (got["label_id"], got["summary_sha256"]) == (it["label_id"], it["summary_sha256"])
        assert (got["groundedness"], got["faithfulness"]) == (answers[it["item"]]["groundedness"],
                                                              answers[it["item"]]["faithfulness"])


# --- C2: the judge agrees with him on at least 18 of 20; else exit 8 with a report ---------------------
#
# Hand-written grade and verdict files (`calibrate` is pure). Disagreements here differ on both
# items, pass against fail, so they are disagreements under any reading of "agrees" (R1 is tested
# separately below).


@dataclass
class CalFiles:
    grades: Path
    verdicts: Path
    bars: Path
    results: Path
    sids: list[str]  # graded story ids, in the order given

    def argv(self, *extra: str, now: str = syn.NOW_ARG) -> list[str]:
        return ["calibrate", "--now", now, "--grades", str(self.grades), "--verdicts", str(self.verdicts),
                "--bars", str(self.bars), "--results", str(self.results), *extra]

    @property
    def result_path(self) -> Path:
        return self.results / f"calibration-{JUDGE_PROMPT}-{syn.NOW_STAMP}.json"


KIND_FOR = {"groundedness": "invented_fact", "faithfulness": "dropped_caveat"}


def stripped_issues(g: str, f: str) -> list[dict[str, str]]:
    out = []
    for item, grade in (("groundedness", g), ("faithfulness", f)):
        if grade != "pass":
            out.append({"item": item, "kind": KIND_FOR[item], "severity": "major" if grade == "fail" else "minor",
                        "field": "summary"})
    return out


def verdict_line(sid: str, ssha: str, g: str, f: str, **over: str) -> dict[str, object]:
    line: dict[str, object] = {"story_id": sid, "summary_sha256": ssha, "judge_model": JUDGE_MODEL,
                               "judge_prompt_version": JUDGE_PROMPT, "judge_prompt_sha256": sha_file(RUBRIC),
                               "judge_effort": JUDGE_EFFORT, "groundedness": g, "faithfulness": f,
                               "issues": stripped_issues(g, f)}
    line.update(over)
    return line


def cal_files(root: Path, pairs: Sequence[tuple[tuple[str, str], tuple[str, str]]], *, spares: int = 2) -> CalFiles:
    """`pairs[i]` = ((his groundedness, his faithfulness), (judge's groundedness, judge's
    faithfulness)) for graded summary i; `spares` more verdicts with no grade."""
    root.mkdir(parents=True, exist_ok=True)
    grades, verdicts, sids = [], [], []
    for i, ((og, of), (jg, jf)) in enumerate(pairs):
        row = syn.make_row(f"kalib{names('', i + 1)[-1]}", "in")
        sid = story_id(row.url)
        ssha = my_summary_sha256(f"invented headline {i}", f"invented summary {i}", None)
        sids.append(sid)
        grades.append({"story_id": sid, "label_id": row.id, "summary_sha256": ssha, "groundedness": og,
                       "faithfulness": of})
        verdicts.append(verdict_line(sid, ssha, jg, jf))
    for j in range(spares):
        row = syn.make_row(f"sparerow{names('', j + 1)[-1]}", "in")
        verdicts.append(verdict_line(story_id(row.url), my_summary_sha256("spare", f"spare {j}", None),
                                     "pass", "pass"))
    grades.sort(key=lambda g: str(g["story_id"]))
    g_path, v_path = root / "calibration_grades.jsonl", root / "verdicts-judge_v1.jsonl"
    g_path.write_text("".join(json.dumps(g) + "\n" for g in grades), encoding="utf-8")
    v_path.write_text("".join(json.dumps(v) + "\n" for v in verdicts), encoding="utf-8")
    bars = root / "bars.yaml"
    bars.write_text(syn.BARS_FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    return CalFiles(grades=g_path, verdicts=v_path, bars=bars, results=root / "results", sids=sids)


PP = ("pass", "pass")
FF = ("fail", "fail")


def agreeing(n_agree: int, n_total: int = 20) -> list[tuple[tuple[str, str], tuple[str, str]]]:
    """`n_agree` summaries where both agree on pass/pass, then pass/pass against fail/fail."""
    return [(PP, PP)] * n_agree + [(PP, FF)] * (n_total - n_agree)


def bar(result: Mapping[str, object], key: str) -> dict[str, Any]:
    rows = cast("list[dict[str, Any]]", result["bars"])
    found = [b for b in rows if b["key"] == key]
    assert len(found) == 1, f"bar {key} not in the result once: {found}"
    return found[0]


def calibrate(files: CalFiles, capsys: pytest.CaptureFixture[str], *extra: str,
              now: str = syn.NOW_ARG) -> tuple[int, str, dict[str, Any] | None]:
    code, out = run(files.argv(*extra, now=now), capsys)
    result = json.loads(files.result_path.read_text(encoding="utf-8")) if files.result_path.exists() else None
    return code, out, result


def test_c2_18_of_20_agreeing_passes_with_exit_0(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(18))
    code, out, result = calibrate(files, capsys)
    assert code == EXIT_PASS
    assert out == f"pass {files.result_path}\n"
    assert result is not None and result["pass"] is True
    assert result["counts"] == {"graded": 20, "agreed": 18, "disagreed": 2, "verdicts": 22}
    b = bar(result, "agree_min")
    assert (b["section"], b["bar"], b["value"], b["numerator"], b["denominator"], b["status"]) == \
        ("judge", 18, 18, 18, 20, "pass")


def test_c2_20_of_20_agreeing_passes(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(20))
    code, _out, result = calibrate(files, capsys)
    assert code == EXIT_PASS
    assert result is not None and result["counts"]["agreed"] == 20 and result["disagreements"] == []


def test_c2_17_of_20_agreeing_fails_with_exit_8_and_a_report(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(17))
    code, out, result = calibrate(files, capsys)
    assert code == EXIT_SHORT == scoring.EXIT_BAR_FAILED
    assert out.startswith(f"fail {files.result_path}: ") and "agree_min" in out
    assert result is not None and result["pass"] is False
    assert result["counts"] == {"graded": 20, "agreed": 17, "disagreed": 3, "verdicts": 22}
    b = bar(result, "agree_min")
    assert (b["value"], b["status"]) == (17, "fail")
    assert bar(result, "calibration_grades")["status"] == "pass"


def test_c2_failure_report_lists_each_disagreement_by_story_and_items(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(17))
    _code, _out, result = calibrate(files, capsys)
    assert result is not None
    got = sorted(result["disagreements"], key=lambda d: d["story_id"])
    want = sorted(({"story_id": sid, "items": ["groundedness", "faithfulness"]} for sid in files.sids[17:]),
                  key=lambda d: str(d["story_id"]))
    assert got == want


def test_c2_spare_verdicts_with_no_grade_are_ignored(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(18), spares=2)
    lines = read_jsonl(files.verdicts)
    for line in lines[20:]:  # the spares disagree with nothing: they have no grade
        line.update(groundedness="fail", faithfulness="fail", issues=stripped_issues("fail", "fail"))
    files.verdicts.write_text("".join(json.dumps(v) + "\n" for v in lines), encoding="utf-8")
    code, _out, result = calibrate(files, capsys)
    assert code == EXIT_PASS
    assert result is not None and result["counts"] == {"graded": 20, "agreed": 18, "disagreed": 2, "verdicts": 22}


def test_c2_end_to_end_bundle_desk_import_calibrate_passes_when_he_matches_the_judge(tmp_path: Path, capsys):
    sc = build(tmp_path)
    # plant on rows of the bundle's order, so all three are certainly judged, bundled and graded
    a, b, c = sc.order()[:3]
    planted = {a: [MINOR_CAVEAT], b: [MAJOR_INVENTED], c: [MINOR_SIDE, MINOR_CAVEAT]}
    plant(sc, planted)
    seed = make_seed(sc, capsys)
    assert_planted_in_bundle(sc, planted)
    graded = {sc.name_of(it["label_id"]) for it in seed["items"]}
    assert set(planted) <= graded, "a planted row is not among the 20 he grades"
    answers = {}
    for it in seed["items"]:
        issues = planted.get(sc.name_of(it["label_id"]), [])
        answers[it["item"]] = {"groundedness": grade_of(issues, "groundedness"),
                               "faithfulness": grade_of(issues, "faithfulness")}
    write_answers(sc, answers)
    code, out = run(sc.import_argv(), capsys)
    assert code == EXIT_PASS, out
    files = CalFiles(grades=sc.grades_out, verdicts=sc.verdicts_out, bars=sc.bars, results=sc.results, sids=[])
    code, out, result = calibrate(files, capsys)
    assert code == EXIT_PASS, out
    assert result is not None
    assert result["counts"] == {"graded": 20, "agreed": 20, "disagreed": 0, "verdicts": 22}


def test_c2_end_to_end_fails_with_exit_8_when_he_disagrees_on_3(tmp_path: Path, capsys):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    answers = all_pass_answers(seed)
    for item in ("c03", "c07", "c11"):
        answers[item] = {"groundedness": "fail", "faithfulness": "fail"}
    write_answers(sc, answers)
    code, out = run(sc.import_argv(), capsys)
    assert code == EXIT_PASS, out
    files = CalFiles(grades=sc.grades_out, verdicts=sc.verdicts_out, bars=sc.bars, results=sc.results, sids=[])
    code, out, result = calibrate(files, capsys)
    assert code == EXIT_SHORT
    assert result is not None and result["pass"] is False and result["counts"]["agreed"] == 17
    by_item = {it["item"]: it["story_id"] for it in seed["items"]}
    assert sorted(d["story_id"] for d in result["disagreements"]) == sorted(by_item[i] for i in ("c03", "c07", "c11"))


# --- C2 on the real committed files (Kirushanth's card, 13 Dec, "Judge gates major issues only") ------------

REAL_GRADES = REPO / "config" / "testset" / "calibration_grades.jsonl"
REAL_VERDICTS = REPO / "pipeline" / "eval" / "calibration" / "verdicts-judge_v1.jsonl"
REAL_BARS = REPO / "pipeline" / "eval" / "bars.yaml"


def real_calibrate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str, CalFiles,
                                                                                 dict[str, Any] | None]:
    """`calibrate` on his committed grades, the judge's committed verdicts and the committed bars,
    writing only into tmp. Pure: `_offline` refuses any transport or getter."""
    files = CalFiles(grades=REAL_GRADES, verdicts=REAL_VERDICTS, bars=REAL_BARS, results=tmp_path / "results",
                     sids=[])
    code, out, result = calibrate(files, capsys)
    return code, out, files, result


def test_c2_real_committed_files_pass_with_19_of_20_agreed_and_14_exact(tmp_path: Path, capsys):
    before = {p: p.read_bytes() for p in (REAL_GRADES, REAL_VERDICTS, REAL_BARS)}
    code, out, files, result = real_calibrate(tmp_path, capsys)
    assert code == EXIT_PASS, out
    assert out == f"pass {files.result_path}\n"
    assert result is not None and result["pass"] is True
    assert result["rule"] == "major_issues_match"
    assert result["counts"] == {"graded": 20, "agreed": 19, "disagreed": 1, "verdicts": 22}
    assert result["metrics"]["exact_agreed"] == 14
    b = bar(result, "agree_min")
    assert (b["bar"], b["value"], b["numerator"], b["denominator"], b["status"]) == (18, 19, 19, 20, "pass")
    assert bar(result, "calibration_grades")["status"] == "pass"
    assert result["grades_sha256"] == sha_file(REAL_GRADES)
    assert result["verdicts_sha256"] == sha_file(REAL_VERDICTS)
    assert {p: p.read_bytes() for p in before} == before  # read only


def test_c2_real_the_one_disagreement_is_the_one_summary_he_graded_fail(tmp_path: Path, capsys):
    """His card: only one summary differs (his fail against the judge's not-fail). Found from the files."""
    grades = read_jsonl(REAL_GRADES)
    verdicts = {v["story_id"]: v for v in read_jsonl(REAL_VERDICTS)}
    failed = [g for g in grades if "fail" in (g["groundedness"], g["faithfulness"])]
    assert len(failed) == 1  # one summary in 20 graded fail: the limit the README records
    g = failed[0]
    v = verdicts[g["story_id"]]
    items = [i for i in ("groundedness", "faithfulness") if (g[i] == "fail") != (v[i] == "fail")]
    assert items
    _code, _out, _files, result = real_calibrate(tmp_path, capsys)
    assert result is not None
    assert result["disagreements"] == [{"story_id": g["story_id"], "items": items}]


def test_c2_real_files_make_no_model_call_or_network_use(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch):
    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("calibrate on the committed files built a meter or made a model call")

    monkeypatch.setattr(meter.Meter, "__init__", refuse)
    monkeypatch.setattr(meter.RecordedTransport, "__init__", refuse)  # sockets are off for the session too
    code, out, _files, _result = real_calibrate(tmp_path, capsys)
    assert code == EXIT_PASS, out


# --- calibrate: bars, result file, exit codes ------------------------------------------------------------


def test_calibrate_19_graded_fails_calibration_grades_with_its_note(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(19, 19))
    code, out, result = calibrate(files, capsys)
    assert code == EXIT_SHORT
    assert result is not None
    b = bar(result, "calibration_grades")
    assert (b["bar"], b["value"], b["status"], b["note"]) == (20, 19, "fail", "graded 19, need exactly 20")
    assert bar(result, "agree_min")["status"] == "fail"  # 19 of 19 agree, but graded != 20
    assert "calibration_grades" in out


def test_calibrate_21_graded_fails_calibration_grades_exactly_20(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(21, 21))
    code, _out, result = calibrate(files, capsys)
    assert code == EXIT_SHORT
    assert result is not None
    b = bar(result, "calibration_grades")
    assert (b["value"], b["status"], b["note"]) == (21, "fail", "graded 21, need exactly 20")
    assert bar(result, "agree_min")["status"] == "fail"


def test_calibrate_result_file_name_and_header(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(19))
    _code, _out, result = calibrate(files, capsys)
    assert files.result_path.is_file()
    assert result is not None
    assert result["version"] == calibration.RESULT_VERSION == 1
    assert result["kind"] == "calibration"
    assert (result["judge_model"], result["judge_prompt_version"], result["judge_effort"]) == \
        (JUDGE_MODEL, JUDGE_PROMPT, JUDGE_EFFORT)
    assert result["judge_prompt_sha256"] == sha_file(RUBRIC)
    assert result["git_sha"] == GIT_SHA
    assert result["now"].startswith("2026-12-11")


def test_calibrate_result_records_input_hashes(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(19))
    _code, _out, result = calibrate(files, capsys)
    assert result is not None
    assert result["grades_sha256"] == sha_file(files.grades)
    assert result["verdicts_sha256"] == sha_file(files.verdicts)
    assert result["bars_sha256"] == sha_file(files.bars)


def test_calibrate_result_keys_hold_ids_grades_counts_and_hashes_only(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(18))
    _code, _out, result = calibrate(files, capsys)
    assert result is not None
    assert set(result) == {"version", "kind", "pass", "rule", "judge_model", "judge_prompt_version",
                           "judge_prompt_sha256", "judge_effort", "now", "git_sha", "grades_sha256",
                           "verdicts_sha256", "bars_sha256", "counts", "metrics", "disagreements", "bars"}
    text = files.result_path.read_text(encoding="utf-8")
    for needle in (syn.HOST, "https://", "Invented headline", "invented summary", "claim"):
        assert needle not in text, needle


def test_calibrate_result_records_every_bar_of_every_section(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(18))
    _code, _out, result = calibrate(files, capsys)
    assert result is not None
    got = [(b["section"], b["key"]) for b in result["bars"]]
    assert sorted(got) == sorted((s, k) for s in KEYS for k in KEYS[s])
    for b in result["bars"]:
        if b["section"] != "judge":
            assert b["status"] == "not_in_this_eval"


def test_calibrate_result_format_sorted_keys_two_space_indent_trailing_newline(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(18))
    _code, _out, result = calibrate(files, capsys)
    assert files.result_path.read_text(encoding="utf-8") == json.dumps(result, indent=2, sort_keys=True) + "\n"


def test_calibrate_metrics_tables_grade_counts_and_lenient_count(tmp_path: Path, capsys):
    pairs = ([(PP, PP)] * 16 + [(("minor", "pass"), ("minor", "pass"))]
             + [(("pass", "minor"), ("pass", "minor"))] + [(PP, FF)] + [(("fail", "pass"), PP)])
    files = cal_files(tmp_path, pairs)
    _code, _out, result = calibrate(files, capsys)
    assert result is not None
    m = result["metrics"]
    g_table = {"pass": gc(p=17, f=1), "minor": gc(m=1), "fail": gc(p=1)}
    f_table = {"pass": gc(p=18, f=1), "minor": gc(m=1), "fail": gc()}
    assert m["per_item"]["groundedness"] == {"agreed": 18, "table": g_table}
    assert m["per_item"]["faithfulness"] == {"agreed": 19, "table": f_table}
    assert m["owner_grades"] == {"groundedness": {"pass": 18, "minor": 1, "fail": 1},
                                 "faithfulness": {"pass": 19, "minor": 1, "fail": 0}}
    assert m["judge_grades"] == {"groundedness": {"pass": 18, "minor": 1, "fail": 1},
                                 "faithfulness": {"pass": 18, "minor": 1, "fail": 1}}
    # pass versus not-pass on both items: the two pass/minor-only summaries agree, the last two don't
    assert m["lenient_agreed"] == 18
    assert m["exact_agreed"] == 18
    assert result["counts"]["agreed"] == 18


def test_calibrate_existing_result_is_bad_input_and_kept(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(20))
    files.results.mkdir()
    files.result_path.write_text('{"kept": true}\n', encoding="utf-8")
    code, out = run(files.argv(), capsys)
    assert code == EXIT_BAD_INPUT
    assert out.startswith("error:")
    assert files.result_path.read_text(encoding="utf-8") == '{"kept": true}\n'


def _repeat_grade(files: CalFiles) -> None:
    lines = files.grades.read_text(encoding="utf-8").splitlines()
    files.grades.write_text("\n".join([*lines, lines[0]]) + "\n", encoding="utf-8")


def _grade_without_verdict(files: CalFiles) -> None:
    lines = [v for v in read_jsonl(files.verdicts) if v["story_id"] != files.sids[0]]
    files.verdicts.write_text("".join(json.dumps(v) + "\n" for v in lines), encoding="utf-8")


def _summary_hash_differs(files: CalFiles) -> None:
    lines = read_jsonl(files.verdicts)
    for v in lines:
        if v["story_id"] == files.sids[0]:
            v["summary_sha256"] = "0" * 64
    files.verdicts.write_text("".join(json.dumps(v) + "\n" for v in lines), encoding="utf-8")


def _judge_fields_disagree(files: CalFiles) -> None:
    lines = read_jsonl(files.verdicts)
    lines[3]["judge_effort"] = "high"
    files.verdicts.write_text("".join(json.dumps(v) + "\n" for v in lines), encoding="utf-8")


def _broken_grades(files: CalFiles) -> None:
    files.grades.write_text(files.grades.read_text(encoding="utf-8") + "{not json\n", encoding="utf-8")


def _broken_verdicts(files: CalFiles) -> None:
    files.verdicts.write_text(files.verdicts.read_text(encoding="utf-8") + "{not json\n", encoding="utf-8")


def _bad_grade_value(files: CalFiles) -> None:
    lines = read_jsonl(files.grades)
    lines[0]["faithfulness"] = "major"
    files.grades.write_text("".join(json.dumps(g) + "\n" for g in lines), encoding="utf-8")


def _broken_bars(files: CalFiles) -> None:
    files.bars.write_text("version: 1\njudge:\n  agree_min: eighteen\n", encoding="utf-8")


CALIBRATE_BAD: dict[str, Callable[[CalFiles], None]] = {
    "repeated_story_id": _repeat_grade,
    "grade_with_no_verdict": _grade_without_verdict,
    "summary_sha256_differs_from_verdict": _summary_hash_differs,
    "verdict_judge_fields_disagree": _judge_fields_disagree,
    "broken_grades_file": _broken_grades,
    "broken_verdicts_file": _broken_verdicts,
    "grade_not_pass_minor_or_fail": _bad_grade_value,
    "broken_bars_file": _broken_bars,
}


@pytest.mark.parametrize("case", sorted(CALIBRATE_BAD))
def test_calibrate_bad_input_is_exit_3_and_writes_no_result(tmp_path: Path, capsys, case: str):
    files = cal_files(tmp_path, agreeing(20))
    CALIBRATE_BAD[case](files)
    code, out = run(files.argv(), capsys)
    assert code == EXIT_BAD_INPUT
    assert out.startswith("error:")
    assert not files.results.exists() or list(files.results.iterdir()) == []


def test_calibrate_now_without_offset_is_exit_3(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(20))
    code, out = run(files.argv(now="2026-12-11T07:00:00"), capsys)
    assert code == EXIT_BAD_INPUT
    assert out.startswith("error:")
    assert not files.results.exists() or list(files.results.iterdir()) == []


def test_calibrate_makes_no_model_call_and_needs_no_key(tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch):
    def refuse(*_a: object, **_k: object) -> None:
        raise AssertionError("calibrate built a meter or made a model call")

    monkeypatch.setattr(meter.Meter, "__init__", refuse)
    monkeypatch.setattr(meter.RecordedTransport, "__init__", refuse)
    files = cal_files(tmp_path, agreeing(19))
    code, _out, result = calibrate(files, capsys)
    assert code == EXIT_PASS and result is not None


# --- calibration-bundle ---------------------------------------------------------------------------------


def test_bundle_holds_exactly_the_three_files(tmp_path: Path, capsys):
    sc = build(tmp_path)
    code, out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    assert out == f"ok {sc.bundle} 22 items\n"
    assert sorted(p.name for p in sc.bundle.iterdir()) == ["manifest.json", "summaries.jsonl", "verdicts.jsonl"]
    assert not any(p.is_symlink() for p in sc.bundle.iterdir())


def test_bundle_takes_only_dev_rows_never_a_heldout_one(tmp_path: Path, capsys):
    sc = build(tmp_path, dev=22, heldout=6)
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    m = bundle_manifest(sc)
    heldout_ids = {r.id for r in sc.heldout}
    assert not ({it["label_id"] for it in m["items"]} & heldout_ids)
    heldout_sids = {story_id(r.url) for r in sc.heldout}
    assert not any(n.split("-", 1)[1] in heldout_sids for n in sc.dumped()), "a held-out story was requested"
    bundle_text = "".join(p.read_text(encoding="utf-8") for p in sc.bundle.iterdir())
    for r in sc.heldout:
        assert r.id not in bundle_text and story_id(r.url) not in bundle_text and r.title not in bundle_text


def test_bundle_takes_only_rows_on_hosts_in_label_id_order(tmp_path: Path, capsys):
    sc = build(tmp_path, dev=24, second=4)
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    m = bundle_manifest(sc)
    assert m["hosts"] == [syn.HOST]
    assert [it["label_id"] for it in m["items"]] == [sc.row(n).id for n in sc.order()[:22]]
    second_sids = {story_id(r.url) for r in sc.second}
    assert not any(n.split("-", 1)[1] in second_sids for n in sc.dumped()), "a story off --hosts was requested"


def test_bundle_stops_once_22_are_judged(tmp_path: Path, capsys):
    sc = build(tmp_path, dev=26)
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    assert calibration.BUNDLE_COUNT == 22
    m = bundle_manifest(sc)
    assert m["count"] == 22 and len(m["items"]) == 22
    first = sc.order()[:22]
    want = sorted([f"summarise-{sc.sid(n)}" for n in first] + [f"judge-{sc.sid(n)}" for n in first])
    assert sc.dumped() == want


def test_bundle_count_flag_sets_how_many_are_judged(tmp_path: Path, capsys):
    sc = build(tmp_path, dev=24)
    code, out = make_bundle(sc, capsys, "--count", "20")
    assert code == EXIT_PASS
    assert out == f"ok {sc.bundle} 20 items\n"
    assert len(bundle_manifest(sc)["items"]) == 20


def test_bundle_manifest_header_fields(tmp_path: Path, capsys):
    sc = build(tmp_path)
    make_bundle(sc, capsys)
    m = bundle_manifest(sc)
    assert set(m) == {"version", "kind", "complete", "now", "git_sha", "summary_model", "summary_prompt_version",
                      "summary_prompt_sha256", "judge_model", "judge_prompt_version", "judge_prompt_sha256",
                      "judge_effort", "judge_max_tokens", "labels_sha256", "manifest_sha256", "hosts", "count",
                      "items", "missing", "unjudged", "dropped_article_text", "verdicts_sha256", "cost",
                      "from_blurb"}  # from_blurb: paywall fallback, 11 Dec
    assert (m["version"], m["kind"], m["complete"]) == (calibration.BUNDLE_VERSION, "calibration-bundle", True)
    assert m["version"] == 1
    assert m["git_sha"] == GIT_SHA
    assert (m["summary_model"], m["summary_prompt_version"]) == (MODEL, PROMPT)
    assert (m["judge_model"], m["judge_prompt_version"], m["judge_effort"], m["judge_max_tokens"]) == \
        (judge.MODEL, judge.PROMPT_VERSION, judge.EFFORT, judge.MAX_TOKENS)
    assert m["now"].startswith("2026-12-11")


def test_bundle_manifest_hashes(tmp_path: Path, capsys):
    sc = build(tmp_path)
    make_bundle(sc, capsys)
    m = bundle_manifest(sc)
    assert m["summary_prompt_sha256"] == sha_file(SUMMARY_PROMPT_FILE)
    assert m["judge_prompt_sha256"] == sha_file(RUBRIC)
    assert m["labels_sha256"] == sha_file(sc.labels)
    assert m["manifest_sha256"] == sha_file(sc.manifest)
    assert m["verdicts_sha256"] == sha_file(sc.bundle / "verdicts.jsonl")


def test_bundle_items_carry_text_and_summary_hashes_never_text(tmp_path: Path, capsys):
    sc = build(tmp_path)
    make_bundle(sc, capsys)
    m = bundle_manifest(sc)
    for it in m["items"]:
        assert set(it) == {"label_id", "story_id", "text_sha256", "text_words", "summary_sha256"}
        name = sc.name_of(it["label_id"])
        assert it["story_id"] == sc.sid(name)
        text = extracted(name)
        assert it["text_sha256"] == sha_bytes(text.encode("utf-8"))
        assert it["text_words"] == len(text.split())
        assert it["summary_sha256"] == my_summary_sha256(headline(name), clean_summary(name), WHY)


def test_bundle_summaries_jsonl_one_line_per_item_in_order(tmp_path: Path, capsys):
    sc = build(tmp_path)
    make_bundle(sc, capsys)
    m = bundle_manifest(sc)
    lines = read_jsonl(sc.bundle / "summaries.jsonl")
    assert [s["story_id"] for s in lines] == [it["story_id"] for it in m["items"]]
    for s, it in zip(lines, m["items"], strict=True):
        assert set(s) == {"story_id", "headline", "summary", "why"}
        assert my_summary_sha256(s["headline"], s["summary"], s["why"]) == it["summary_sha256"]


def test_bundle_verdicts_are_stripped_with_no_claim(tmp_path: Path, capsys):
    sc = build(tmp_path)
    # plant on the first two rows of the bundle's order, so both are certainly judged and bundled
    first, second = sc.order()[:2]
    sc.write_judge(first, [MINOR_CAVEAT])
    sc.write_judge(second, [MAJOR_INVENTED, MINOR_SIDE])
    code, out = make_bundle(sc, capsys)
    assert code == EXIT_PASS, out
    m = bundle_manifest(sc)
    lines = read_jsonl(sc.bundle / "verdicts.jsonl")
    assert [v["story_id"] for v in lines] == [it["story_id"] for it in m["items"]]
    assert "claim" not in set(json_keys(lines))
    by_sid = {v["story_id"]: v for v in lines}
    for v, it in zip(lines, m["items"], strict=True):
        assert set(v) == VERDICT_KEYS
        assert v["summary_sha256"] == it["summary_sha256"]
        assert (v["judge_model"], v["judge_prompt_version"], v["judge_effort"]) == \
            (JUDGE_MODEL, JUDGE_PROMPT, JUDGE_EFFORT)
        assert v["judge_prompt_sha256"] == sha_file(RUBRIC)
        for i in v["issues"]:
            assert set(i) == {"item", "kind", "severity", "field"}
    major = by_sid[sc.sid(second)]
    assert (major["groundedness"], major["faithfulness"]) == ("fail", "pass")
    assert sorted((i["kind"], i["severity"]) for i in major["issues"]) == [("invented_fact", "major"),
                                                                            ("wrong_detail", "minor")]
    minor = by_sid[sc.sid(first)]
    assert (minor["groundedness"], minor["faithfulness"]) == ("pass", "minor")
    assert [(i["kind"], i["severity"]) for i in minor["issues"]] == [("dropped_caveat", "minor")]


def test_bundle_holds_no_source_text_anywhere_in_bundle_or_out(tmp_path: Path, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    sc = build(tmp_path)
    _code, stdout = make_bundle(sc, capsys)
    page_windows: set[tuple[str, ...]] = set()
    for name in sc.by_name:
        page_windows |= windows(extracted(name))
    assert article_text_holders(sc.bundle, page_windows) == []
    assert article_text_holders(sc.out, page_windows) == []
    for folder in (sc.bundle, sc.out):
        for mark in (SOURCE_MARK, MIDDLE_MARK):
            assert syn.files_containing(folder, mark) == [], (folder, mark)
    assert SOURCE_MARK not in stdout and SOURCE_MARK not in caplog.text


def test_bundle_never_holds_texts_cost_requests_or_checks(tmp_path: Path, capsys):
    sc = build(tmp_path)
    make_bundle(sc, capsys)
    assert (sc.out / "cost.jsonl").is_file()
    for name in ("texts.jsonl", "cost.jsonl", "checks.jsonl", "judge.jsonl", "summary.jsonl", "log.jsonl"):
        assert not (sc.bundle / name).exists(), name


def test_bundle_summary_copying_20_words_is_dropped_before_its_judge_call(tmp_path: Path, capsys):
    sc = build(tmp_path, dev=24)
    order = sc.order()
    copier = order[2]
    sc.write_summarise(copier, "copy")
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    m = bundle_manifest(sc)
    assert m["dropped_article_text"] == [sc.sid(copier)]
    assert sc.sid(copier) not in {it["story_id"] for it in m["items"]}
    assert f"judge-{sc.sid(copier)}" not in sc.dumped(), "the copying summary was sent to the judge"
    assert f"summarise-{sc.sid(copier)}" in sc.dumped()
    assert [it["label_id"] for it in m["items"]] == [sc.row(n).id for n in order[:23] if n != copier]
    assert copying_summary(copier) not in (sc.bundle / "summaries.jsonl").read_text(encoding="utf-8")


def test_bundle_unjudged_summary_is_listed_and_the_next_row_taken(tmp_path: Path, capsys):
    sc = build(tmp_path, dev=24)
    order = sc.order()
    bad = order[4]
    sc.write_judge(bad, text="not json at all")
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    m = bundle_manifest(sc)
    assert m["unjudged"] == [sc.sid(bad)]
    assert [it["label_id"] for it in m["items"]] == [sc.row(n).id for n in order[:23] if n != bad]
    assert sc.sid(bad) not in (sc.bundle / "summaries.jsonl").read_text(encoding="utf-8")


def test_bundle_missing_page_is_listed_and_the_next_row_taken(tmp_path: Path, capsys):
    sc = build(tmp_path, dev=24)
    order = sc.order()
    gone = order[1]
    (sc.pages / f"{sc.row(gone).id}.html").unlink()
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    m = bundle_manifest(sc)
    assert {"id": sc.row(gone).id, "reason": "no_page_file"} in m["missing"]
    assert [it["label_id"] for it in m["items"]] == [sc.row(n).id for n in order[:23] if n != gone]


def test_bundle_cost_is_metered_by_stage_and_summed_in_the_manifest(tmp_path: Path, capsys):
    sc = build(tmp_path)
    make_bundle(sc, capsys)
    rows = syn.cost_rows(sc.out)
    assert sorted({(r["stage"], r["model"], r["prompt_version"]) for r in rows}) == \
        [("judge", JUDGE_MODEL, JUDGE_PROMPT), ("summarise", MODEL, PROMPT)]
    cost = bundle_manifest(sc)["cost"]
    assert cost["calls"] == len(rows) == 44
    assert cost["usd"] == pytest.approx(sum(r["usd"] for r in rows))
    assert set(cost["by_stage"]) == {"summarise", "judge"}
    assert cost["by_stage"]["judge"]["calls"] == 22
    assert cost["by_stage"]["summarise"]["calls"] == 22


def test_bundle_short_of_20_writes_an_incomplete_bundle_and_exits_8(tmp_path: Path, capsys):
    sc = build(tmp_path, dev=19)
    code, out = make_bundle(sc, capsys)
    assert code == EXIT_SHORT
    assert out == f"short {sc.bundle} 19 items\n"
    m = bundle_manifest(sc)
    assert m["complete"] is False and len(m["items"]) == 19


def test_bundle_cost_cap_is_exit_2_and_no_bundle(tmp_path: Path, capsys):
    sc = build(tmp_path)
    pricey = dict(USAGE, output_tokens=100_000)  # $2.00 on Opus: one judge call passes any run cap here
    for name in sc.order():
        sc.write_judge(name, usage=pricey)
    code, out = make_bundle(sc, capsys)
    assert code == EXIT_COST_CAP
    assert out.startswith("error:")
    assert not sc.bundle.exists() or list(sc.bundle.iterdir()) == []
    assert len([r for r in syn.cost_rows(sc.out) if r["stage"] == "judge"]) == 1


def test_bundle_missing_recording_is_exit_1_never_a_live_call(tmp_path: Path, capsys):
    sc = build(tmp_path)
    (sc.replies / f"judge-{sc.sid(sc.order()[3])}.json").unlink()
    code, out = make_bundle(sc, capsys)
    assert code == EXIT_ERROR
    assert out.startswith("error:")


def _nonempty_bundle(sc: Cal) -> list[str]:
    sc.bundle.mkdir(parents=True)
    (sc.bundle / "old.txt").write_text("left over\n", encoding="utf-8")
    return sc.bundle_argv()


def _now_without_offset(sc: Cal) -> list[str]:
    argv = sc.bundle_argv()
    argv[argv.index("--now") + 1] = "2026-12-11T07:00:00"
    return argv


BUNDLE_BAD: dict[str, Callable[[Cal], list[str]]] = {
    "non_empty_bundle_folder": _nonempty_bundle,
    "count_under_calibration_grades": lambda sc: sc.bundle_argv("--count", "19"),
    "unknown_hosts_entry": lambda sc: sc.bundle_argv(hosts=f"{syn.HOST},{UNLISTED_HOST}"),
    "now_without_offset": _now_without_offset,
}


@pytest.mark.parametrize("case", sorted(BUNDLE_BAD))
def test_bundle_bad_input_is_exit_3_and_requests_nothing(tmp_path: Path, capsys, case: str):
    sc = build(tmp_path)
    code, out = run(BUNDLE_BAD[case](sc), capsys)
    assert code == EXIT_BAD_INPUT
    assert out.startswith("error:")
    assert not (sc.out / "cost.jsonl").exists()
    assert sc.dumped() == []
    assert not (sc.bundle / "manifest.json").exists()


def test_bundle_resume_reuses_summaries_and_verdicts_at_no_cost(tmp_path: Path, capsys):
    sc = build(tmp_path)
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    first = (sc.bundle / "verdicts.jsonl").read_bytes()
    calls = len(syn.cost_rows(sc.out))
    for p in sc.bundle.iterdir():
        p.unlink()
    for f in sc.replies.glob("*.json"):
        f.unlink()  # any new call would be a missing recording (exit 1)
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    assert len(syn.cost_rows(sc.out)) == calls
    assert (sc.bundle / "verdicts.jsonl").read_bytes() == first


# --- calibration-desk -------------------------------------------------------------------------------------


def test_desk_changed_page_is_skipped_for_a_spare(tmp_path: Path, capsys):
    sc = build(tmp_path)
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    items = bundle_manifest(sc)["items"]
    changed = sc.name_of(items[1]["label_id"])
    sc.write_page(changed, source_text(changed).replace("forty lanterns", "fifty lanterns"))
    code, out = run(sc.desk_argv(), capsys)
    assert code == EXIT_PASS, out
    seed = json.loads(sc.seed.read_text(encoding="utf-8"))
    kept = [it["story_id"] for it in items if it["story_id"] != sc.sid(changed)][:20]
    assert [it["story_id"] for it in seed["items"]] == kept
    assert [it["item"] for it in seed["items"]] == [f"c{n:02d}" for n in range(1, 21)]


def test_desk_missing_page_is_skipped_for_a_spare(tmp_path: Path, capsys):
    sc = build(tmp_path)
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    items = bundle_manifest(sc)["items"]
    gone = sc.name_of(items[0]["label_id"])
    (sc.pages / f"{sc.row(gone).id}.html").unlink()
    code, _out = run(sc.desk_argv(), capsys)
    assert code == EXIT_PASS
    seed = json.loads(sc.seed.read_text(encoding="utf-8"))
    assert sc.sid(gone) not in [it["story_id"] for it in seed["items"]]
    assert len(seed["items"]) == 20


def test_desk_fewer_than_20_kept_is_exit_8_and_no_seed(tmp_path: Path, capsys):
    sc = build(tmp_path)
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    for it in bundle_manifest(sc)["items"][:3]:
        name = sc.name_of(it["label_id"])
        sc.write_page(name, source_text(name).replace("forty lanterns", "fifty lanterns"))
    code, out = run(sc.desk_argv(), capsys)
    assert code == EXIT_SHORT
    assert out == "short 19 items\n"
    assert not sc.seed.exists()


def test_desk_heldout_id_in_the_bundle_is_exit_3(tmp_path: Path, capsys):
    sc = build(tmp_path)
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    item_row = sc.row(sc.name_of(bundle_manifest(sc)["items"][5]["label_id"]))
    syn.write_manifest(sc.manifest, [*sc.heldout, item_row])  # that bundle item is now held out
    code, out = run(sc.desk_argv(), capsys)
    assert code == EXIT_BAD_INPUT
    assert out.startswith("error:")
    assert not sc.seed.exists()


def test_desk_summary_not_matching_its_hash_is_exit_3_without_quoting_it(tmp_path: Path, capsys):
    sc = build(tmp_path)
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    path = sc.bundle / "summaries.jsonl"
    lines = read_jsonl(path)
    lines[2]["summary"] = lines[2]["summary"].replace("brighter", "dimmer")
    path.write_text("".join(json.dumps(s) + "\n" for s in lines), encoding="utf-8")
    code, out = run(sc.desk_argv(), capsys)
    assert code == EXIT_BAD_INPUT
    assert out.startswith("error:")
    assert SUMMARY_MARK not in out and "dimmer" not in out
    assert not sc.seed.exists()


def _extra_file(sc: Cal) -> None:
    (sc.bundle / "texts.jsonl").write_text('{"id": "x"}\n', encoding="utf-8")


def _symlinked_file(sc: Cal) -> None:
    target = sc.root / "elsewhere-summaries.jsonl"
    (sc.bundle / "summaries.jsonl").rename(target)
    (sc.bundle / "summaries.jsonl").symlink_to(target)


def _incomplete(sc: Cal) -> None:
    m = bundle_manifest(sc)
    m["complete"] = False
    (sc.bundle / "manifest.json").write_text(json.dumps(m), encoding="utf-8")


def _wrong_judge_prompt_sha(sc: Cal) -> None:
    m = bundle_manifest(sc)
    m["judge_prompt_sha256"] = "0" * 64
    (sc.bundle / "manifest.json").write_text(json.dumps(m), encoding="utf-8")


def _wrong_summary_prompt_sha(sc: Cal) -> None:
    m = bundle_manifest(sc)
    m["summary_prompt_sha256"] = "0" * 64
    (sc.bundle / "manifest.json").write_text(json.dumps(m), encoding="utf-8")


def _story_id_not_of_its_label(sc: Cal) -> None:
    m = bundle_manifest(sc)
    m["items"][0]["story_id"], m["items"][1]["story_id"] = m["items"][1]["story_id"], m["items"][0]["story_id"]
    (sc.bundle / "manifest.json").write_text(json.dumps(m), encoding="utf-8")


def _summary_line_missing(sc: Cal) -> None:
    path = sc.bundle / "summaries.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")


def _manifest_not_json(sc: Cal) -> None:
    (sc.bundle / "manifest.json").write_text("{not json", encoding="utf-8")


DESK_BAD: dict[str, Callable[[Cal], None]] = {
    "extra_file_in_bundle": _extra_file,
    "symlink_in_bundle": _symlinked_file,
    "manifest_not_complete": _incomplete,
    "judge_prompt_sha256_not_current": _wrong_judge_prompt_sha,
    "summary_prompt_sha256_not_current": _wrong_summary_prompt_sha,
    "story_id_not_of_its_label": _story_id_not_of_its_label,
    "summaries_line_missing": _summary_line_missing,
    "manifest_not_json": _manifest_not_json,
}


@pytest.mark.parametrize("case", sorted(DESK_BAD))
def test_desk_bad_bundle_is_exit_3_and_no_seed(tmp_path: Path, capsys, case: str):
    sc = build(tmp_path)
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    DESK_BAD[case](sc)
    code, out = run(sc.desk_argv(), capsys)
    assert code == EXIT_BAD_INPUT
    assert out.startswith("error:")
    assert not sc.seed.exists()


def test_desk_seed_inside_the_checkout_outside_artifacts_is_exit_3(tmp_path: Path, capsys):
    sc = build(tmp_path)
    code, _out = make_bundle(sc, capsys)
    assert code == EXIT_PASS
    inside = REPO / "pipeline" / "tests" / "_e3_seed_must_not_be_written.json"
    assert not inside.exists()
    try:
        code, out = run(sc.desk_argv(seed=inside), capsys)
        assert code == EXIT_BAD_INPUT
        assert out.startswith("error:")
        assert not inside.exists(), "the seed (article text) was written inside the checkout"
    finally:
        inside.unlink(missing_ok=True)


def test_desk_seed_text_stays_in_the_seed_and_cache(tmp_path: Path, capsys):
    sc = build(tmp_path)
    make_seed(sc, capsys)
    # sc.dumps is the tests-only --dump-requests folder bundle_argv passes: model requests carry the
    # source text by design (README "--dump-requests"); it is outside the repo and never in the bundle.
    holders = syn.files_containing(sc.root, MIDDLE_MARK, skip=[sc.pages, sc.artifacts, sc.desk_cache, sc.dumps])
    assert holders == [sc.seed], f"source text outside the seed, the caches and the request dumps: {holders}"


# --- calibration-import -----------------------------------------------------------------------------------


def test_import_writes_grades_sorted_by_story_id_ids_hashes_and_grades_only(tmp_path: Path, capsys):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    write_answers(sc, all_pass_answers(seed))
    code, out = run(sc.import_argv(), capsys)
    assert code == EXIT_PASS, out
    lines = read_jsonl(sc.grades_out)
    assert [g["story_id"] for g in lines] == sorted(it["story_id"] for it in seed["items"])
    assert all(set(g) == GRADE_LINE_KEYS for g in lines)
    text = sc.grades_out.read_text(encoding="utf-8")
    for needle in (SOURCE_MARK, SUMMARY_MARK, syn.HOST, "Invented headline", "note"):
        assert needle not in text, needle


def test_import_copies_verdicts_byte_for_byte_all_22_lines(tmp_path: Path, capsys):
    sc = build(tmp_path)
    # plant on a row of the bundle's order, so a non-empty issue list is certainly copied
    planted = {sc.order()[0]: [MINOR_CAVEAT]}
    plant(sc, planted)
    seed = make_seed(sc, capsys)
    assert_planted_in_bundle(sc, planted)
    write_answers(sc, all_pass_answers(seed))
    code, out = run(sc.import_argv(), capsys)
    assert code == EXIT_PASS, out
    assert "dropped_caveat" in sc.verdicts_out.read_text(encoding="utf-8")
    assert sc.verdicts_out.read_bytes() == (sc.bundle / "verdicts.jsonl").read_bytes()
    assert len(read_jsonl(sc.verdicts_out)) == 22
    assert sha_file(sc.verdicts_out) == bundle_manifest(sc)["verdicts_sha256"]


def _missing_item(seed: Mapping[str, Any]) -> dict[str, Any]:
    a = all_pass_answers(seed)
    del a["c07"]
    return a


def _extra_item(seed: Mapping[str, Any]) -> dict[str, Any]:
    return {**all_pass_answers(seed), "c21": {"groundedness": "pass", "faithfulness": "pass"}}


def _bad_grade(seed: Mapping[str, Any]) -> dict[str, Any]:
    return {**all_pass_answers(seed), "c03": {"groundedness": "major", "faithfulness": "pass"}}


def _one_grade_only(seed: Mapping[str, Any]) -> dict[str, Any]:
    return {**all_pass_answers(seed), "c04": {"groundedness": "pass"}}


def _extra_key(seed: Mapping[str, Any]) -> dict[str, Any]:
    return {**all_pass_answers(seed), "c05": {"groundedness": "pass", "faithfulness": "pass", "note": "x"}}


IMPORT_BAD_ANSWERS: dict[str, Callable[[Mapping[str, Any]], dict[str, Any]]] = {
    "answer_missing_an_item": _missing_item,
    "answer_for_an_item_not_in_the_seed": _extra_item,
    "grade_not_pass_minor_or_fail": _bad_grade,
    "only_one_grade": _one_grade_only,
    "key_besides_the_two_grades": _extra_key,
}


@pytest.mark.parametrize("case", sorted(IMPORT_BAD_ANSWERS))
def test_import_bad_answers_is_exit_3_and_writes_nothing(tmp_path: Path, capsys, case: str):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    write_answers(sc, IMPORT_BAD_ANSWERS[case](seed))
    code, out = run(sc.import_argv(), capsys)
    assert code == EXIT_BAD_INPUT
    assert out.startswith("error:")
    assert not sc.grades_out.exists() and not sc.verdicts_out.exists()


def _verdicts_tampered(sc: Cal) -> None:
    path = sc.bundle / "verdicts.jsonl"
    lines = read_jsonl(path)
    lines[0]["faithfulness"] = "minor"
    lines[0]["issues"] = [{"item": "faithfulness", "kind": "dropped_caveat", "severity": "minor", "field": "summary"}]
    path.write_text("".join(json.dumps(v) + "\n" for v in lines), encoding="utf-8")


def _verdicts_absent(sc: Cal) -> None:
    (sc.bundle / "verdicts.jsonl").unlink()


def _seed_of_another_bundle(sc: Cal) -> None:
    seed = json.loads(sc.seed.read_text(encoding="utf-8"))
    seed["bundle_manifest_sha256"] = "0" * 64
    sc.seed.write_text(json.dumps(seed), encoding="utf-8")


def _seed_item_not_in_bundle(sc: Cal) -> None:
    seed = json.loads(sc.seed.read_text(encoding="utf-8"))
    seed["items"][0]["story_id"] = "0" * 16
    sc.seed.write_text(json.dumps(seed), encoding="utf-8")


def _grades_out_exists(sc: Cal) -> None:
    sc.grades_out.parent.mkdir(parents=True, exist_ok=True)
    sc.grades_out.write_text("kept\n", encoding="utf-8")


IMPORT_BAD: dict[str, Callable[[Cal], None]] = {
    "verdicts_hash_differs_from_manifest": _verdicts_tampered,
    "verdicts_absent": _verdicts_absent,
    "seed_of_another_bundle": _seed_of_another_bundle,
    "seed_item_not_in_bundle": _seed_item_not_in_bundle,
}


@pytest.mark.parametrize("case", sorted(IMPORT_BAD))
def test_import_bad_bundle_or_seed_is_exit_3_and_writes_nothing(tmp_path: Path, capsys, case: str):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    write_answers(sc, all_pass_answers(seed))
    IMPORT_BAD[case](sc)
    code, out = run(sc.import_argv(), capsys)
    assert code == EXIT_BAD_INPUT
    assert out.startswith("error:")
    assert not sc.grades_out.exists() and not sc.verdicts_out.exists()


def test_import_existing_grades_file_is_exit_3_kept_and_nothing_written(tmp_path: Path, capsys):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    write_answers(sc, all_pass_answers(seed))
    _grades_out_exists(sc)
    code, out = run(sc.import_argv(), capsys)
    assert code == EXIT_BAD_INPUT
    assert out.startswith("error:")
    assert sc.grades_out.read_text(encoding="utf-8") == "kept\n"
    assert not sc.verdicts_out.exists()


def test_import_existing_verdicts_file_is_exit_3_kept_and_nothing_written(tmp_path: Path, capsys):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    write_answers(sc, all_pass_answers(seed))
    sc.verdicts_out.parent.mkdir(parents=True, exist_ok=True)
    sc.verdicts_out.write_text("kept\n", encoding="utf-8")
    code, _out = run(sc.import_argv(), capsys)
    assert code == EXIT_BAD_INPUT
    assert sc.verdicts_out.read_text(encoding="utf-8") == "kept\n"
    assert not sc.grades_out.exists()


# --- the Locked hosts (calibration.HOSTS is a hard limit) ------------------------------------------------


def assert_requested_nothing(sc: Cal) -> None:
    assert not (sc.out / "cost.jsonl").exists()
    assert sc.dumped() == []
    assert not (sc.bundle / "manifest.json").exists()


def assert_quotes_no_story(sc: Cal, out: str) -> None:
    for needle in (SOURCE_MARK, MIDDLE_MARK, SUMMARY_MARK, "Invented headline", "lantern displays"):
        assert needle not in out, needle


def test_bundle_hosts_entry_outside_the_locked_hosts_is_exit_3_and_requests_nothing(
        tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch):
    sc = build(tmp_path, dev=2, second=22)  # 22 usable rows on SECOND_HOST, so only the limit can refuse
    monkeypatch.setattr(calibration, "HOSTS", (syn.HOST,))
    code, out = run(sc.bundle_argv(hosts=SECOND_HOST), capsys)
    assert code == EXIT_BAD_INPUT, out
    assert out.startswith("error:")
    assert_requested_nothing(sc)


def test_bundle_hosts_mixing_a_locked_and_an_outside_host_is_exit_3(tmp_path: Path, capsys,
                                                                   monkeypatch: pytest.MonkeyPatch):
    sc = build(tmp_path)
    monkeypatch.setattr(calibration, "HOSTS", (syn.HOST,))
    code, out = run(sc.bundle_argv(hosts=f"{syn.HOST},{SECOND_HOST}"), capsys)
    assert code == EXIT_BAD_INPUT, out
    assert out.startswith("error:")
    assert_requested_nothing(sc)


def test_bundle_synthetic_hosts_are_refused_under_the_real_locked_hosts(tmp_path: Path, capsys,
                                                                       monkeypatch: pytest.MonkeyPatch):
    sc = build(tmp_path)
    monkeypatch.setattr(calibration, "HOSTS", LOCKED_HOSTS)  # Hindu and Mint only
    code, out = run(sc.bundle_argv(), capsys)
    assert code == EXIT_BAD_INPUT, out
    assert out.startswith("error:")
    assert_requested_nothing(sc)


def bundle_on_both_hosts(sc: Cal, capsys: pytest.CaptureFixture[str]) -> None:
    """A complete bundle on syn.HOST and SECOND_HOST (both allowed by the fixture), with at
    least one item on SECOND_HOST."""
    code, out = run(sc.bundle_argv(hosts=f"{syn.HOST},{SECOND_HOST}"), capsys)
    assert code == EXIT_PASS, out
    on_second = {story_id(r.url) for r in sc.second}
    assert {it["story_id"] for it in bundle_manifest(sc)["items"]} & on_second, "no item on SECOND_HOST"


def set_manifest_hosts(sc: Cal, hosts: list[str]) -> None:
    m = bundle_manifest(sc)
    m["hosts"] = hosts
    (sc.bundle / "manifest.json").write_text(json.dumps(m), encoding="utf-8")


def test_desk_bundle_with_an_item_off_the_locked_hosts_is_exit_3_without_quoting_it(
        tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch):
    sc = build(tmp_path, dev=20, second=4)
    bundle_on_both_hosts(sc, capsys)
    set_manifest_hosts(sc, [syn.HOST])  # only the items' URLs are off the limit
    monkeypatch.setattr(calibration, "HOSTS", (syn.HOST,))
    code, out = run(sc.desk_argv(), capsys)
    assert code == EXIT_BAD_INPUT, out
    assert out.startswith("error:")
    assert_quotes_no_story(sc, out)
    assert not sc.seed.exists()
    cached = [p for p in sc.desk_cache.rglob("*") if p.is_file()] if sc.desk_cache.exists() else []
    assert cached == [], "a page was fetched before the bundle checks refused it"


def test_desk_bundle_whose_manifest_hosts_leave_the_locked_hosts_is_exit_3(tmp_path: Path, capsys,
                                                                          monkeypatch: pytest.MonkeyPatch):
    sc = build(tmp_path)
    code, out = make_bundle(sc, capsys)  # every item on syn.HOST
    assert code == EXIT_PASS, out
    set_manifest_hosts(sc, [syn.HOST, SECOND_HOST])
    monkeypatch.setattr(calibration, "HOSTS", (syn.HOST,))
    code, out = run(sc.desk_argv(), capsys)
    assert code == EXIT_BAD_INPUT, out
    assert out.startswith("error:")
    assert not sc.seed.exists()


def test_desk_synthetic_bundle_is_refused_under_the_real_locked_hosts(tmp_path: Path, capsys,
                                                                     monkeypatch: pytest.MonkeyPatch):
    sc = build(tmp_path)
    code, out = make_bundle(sc, capsys)
    assert code == EXIT_PASS, out
    monkeypatch.setattr(calibration, "HOSTS", LOCKED_HOSTS)  # Hindu and Mint only
    code, out = run(sc.desk_argv(), capsys)
    assert code == EXIT_BAD_INPUT, out
    assert out.startswith("error:")
    assert_quotes_no_story(sc, out)
    assert not sc.seed.exists()


def test_import_bundle_with_an_item_off_the_locked_hosts_is_exit_3_and_writes_nothing(
        tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch):
    sc = build(tmp_path, dev=20, second=4)
    bundle_on_both_hosts(sc, capsys)
    code, out = run(sc.desk_argv(), capsys)
    assert code == EXIT_PASS, out
    write_answers(sc, all_pass_answers(json.loads(sc.seed.read_text(encoding="utf-8"))))
    monkeypatch.setattr(calibration, "HOSTS", (syn.HOST,))
    code, out = run(sc.import_argv(), capsys)
    assert code == EXIT_BAD_INPUT, out
    assert out.startswith("error:")
    assert_quotes_no_story(sc, out)
    assert not sc.grades_out.exists() and not sc.verdicts_out.exists()


def test_import_synthetic_bundle_is_refused_under_the_real_locked_hosts(tmp_path: Path, capsys,
                                                                       monkeypatch: pytest.MonkeyPatch):
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    write_answers(sc, all_pass_answers(seed))
    monkeypatch.setattr(calibration, "HOSTS", LOCKED_HOSTS)  # Hindu and Mint only
    code, out = run(sc.import_argv(), capsys)
    assert code == EXIT_BAD_INPUT, out
    assert out.startswith("error:")
    assert not sc.grades_out.exists() and not sc.verdicts_out.exists()


# --- bars.check_judge ---------------------------------------------------------------------------------------


def metrics(graded: int = 20, agreed: int = 20, verdicts: int = 22) -> calibration.CalibrationMetrics:
    table: dict[Grade, dict[Grade, int]] = {"pass": gc(p=graded), "minor": gc(), "fail": gc()}
    # typed loosely so the red tests type-check before `CalibrationMetrics` grows `exact_agreed` (13 Dec)
    make = cast("Callable[..., calibration.CalibrationMetrics]", calibration.CalibrationMetrics)
    return make(
        graded=graded, agreed=agreed, verdicts=verdicts,
        per_item_agreed={"groundedness": agreed, "faithfulness": agreed},
        tables={"groundedness": table, "faithfulness": table},
        owner_grades={"groundedness": gc(p=graded), "faithfulness": gc(p=graded)},
        judge_grades={"groundedness": gc(p=graded), "faithfulness": gc(p=graded)},
        exact_agreed=agreed, lenient_agreed=agreed, disagreements=())


def check(m: calibration.CalibrationMetrics) -> dict[str, bars_mod.BarResult]:
    results = bars_mod.check_judge(load_bars(syn.BARS_FIXTURE), m)
    return {r.key: r for r in results}


def test_bars_check_judge_order_then_other_sections_not_in_this_eval():
    results = bars_mod.check_judge(load_bars(syn.BARS_FIXTURE), metrics())
    judge_rows = [(r.section, r.key) for r in results if r.section == "judge"]
    assert judge_rows == [("judge", k) for k in KEYS["judge"]]
    assert [(r.section, r.key) for r in results][:len(KEYS["judge"])] == judge_rows
    others = [(r.section, r.key, r.status) for r in results if r.section != "judge"]
    assert sorted(others) == sorted((s, k, "not_in_this_eval") for s in ("scoring", "summaries") for k in KEYS[s])


def test_bars_agree_min_passes_at_18_of_20():
    b = check(metrics(agreed=18))["agree_min"]
    assert (b.bar, b.value, b.numerator, b.denominator, b.status) == (18, 18, 18, 20, "pass")


def test_bars_agree_min_fails_at_17_of_20():
    b = check(metrics(agreed=17))["agree_min"]
    assert (b.value, b.numerator, b.denominator, b.status) == (17, 17, 20, "fail")


def test_bars_agree_min_fails_when_graded_is_not_exactly_20():
    assert check(metrics(graded=19, agreed=19))["agree_min"].status == "fail"
    assert check(metrics(graded=21, agreed=21))["agree_min"].status == "fail"


def test_bars_agree_min_not_measurable_when_nothing_graded():
    b = check(metrics(graded=0, agreed=0))["agree_min"]
    assert b.status == "not_measurable"
    assert b.value is None


def test_bars_calibration_grades_exactly_20():
    ok = check(metrics(graded=20))["calibration_grades"]
    assert (ok.bar, ok.value, ok.status) == (20, 20, "pass")
    short = check(metrics(graded=19, agreed=19))["calibration_grades"]
    assert (short.value, short.status, short.note) == (19, "fail", "graded 19, need exactly 20")
    over = check(metrics(graded=21, agreed=21))["calibration_grades"]
    assert (over.value, over.status, over.note) == (21, "fail", "graded 21, need exactly 20")


# --- calibrated(...) -------------------------------------------------------------------------------------------


def current_judge() -> dict[str, str]:
    return {"model": judge.MODEL, "prompt_version": judge.PROMPT_VERSION, "prompt_sha256": sha_file(RUBRIC),
            "effort": judge.EFFORT}


def commit_at_default_paths(work: Path, files: CalFiles) -> tuple[Path, Path]:
    """Copy the grades and verdicts to their default paths (GRADES_PATH, verdicts_path) under
    `work`, as the committed files sit in the checkout."""
    grades = work / calibration.GRADES_PATH
    verdicts = work / calibration.verdicts_path(JUDGE_PROMPT)
    for src, dst in ((files.grades, grades), (files.verdicts, verdicts)):
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
    return grades, verdicts


def test_calibrated_true_after_a_passing_calibration_of_this_judge(tmp_path: Path, capsys,
                                                                    monkeypatch: pytest.MonkeyPatch):
    files = cal_files(tmp_path / "cal", agreeing(18))
    code, _out, _result = calibrate(files, capsys)
    assert code == EXIT_PASS
    work = tmp_path / "work"
    commit_at_default_paths(work, files)
    monkeypatch.chdir(work)  # the defaults are read from the working folder (the checkout root)
    assert calibration.calibrated(files.results, **current_judge()) is True


def calibrated_with(results: Path, *, grades: Path, verdicts: Path) -> bool:
    """`calibrated(...)` for the current judge with the 🆕 `grades=` and `verdicts=` overrides
    (README); typed loosely so the red tests type-check before the stub grows the keywords."""
    call = cast("Callable[..., bool]", calibration.calibrated)
    return call(results, **current_judge(), grades=grades, verdicts=verdicts)


def test_calibrated_true_with_explicit_grades_and_verdicts_paths(tmp_path: Path, capsys,
                                                                 monkeypatch: pytest.MonkeyPatch):
    files = cal_files(tmp_path / "cal", agreeing(18))
    code, _out, _result = calibrate(files, capsys)
    assert code == EXIT_PASS
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(empty)  # nothing at the default paths: only the explicit files count
    assert calibrated_with(files.results, grades=files.grades, verdicts=files.verdicts) is True


def test_calibrated_false_for_a_forged_passing_result_with_no_grades_file(tmp_path: Path, capsys,
                                                                          monkeypatch: pytest.MonkeyPatch):
    """A genuine passing result copied somewhere with no committed grades or verdicts beside it."""
    files = cal_files(tmp_path / "cal", agreeing(20))
    code, _out, _result = calibrate(files, capsys)
    assert code == EXIT_PASS
    forged = tmp_path / "forged" / "results"
    forged.mkdir(parents=True)
    (forged / files.result_path.name).write_bytes(files.result_path.read_bytes())
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    assert not (work / calibration.GRADES_PATH).exists()
    assert calibration.calibrated(forged, **current_judge()) is False


def test_calibrated_false_for_a_hand_written_passing_result_matching_no_committed_file(
        tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch):
    """Committed grades and verdicts exist, but the forged result's hashes are not theirs."""
    files = cal_files(tmp_path / "cal", agreeing(20))
    work = tmp_path / "work"
    commit_at_default_paths(work, files)
    results = tmp_path / "results"
    results.mkdir()
    forged = {"version": 1, "kind": "calibration", "pass": True, "rule": calibration.RULE,
              "judge_model": judge.MODEL, "judge_prompt_version": judge.PROMPT_VERSION,
              "judge_prompt_sha256": sha_file(RUBRIC), "judge_effort": judge.EFFORT,
              "now": "2026-12-11T01:30:00+00:00", "git_sha": GIT_SHA,
              "grades_sha256": "0" * 64, "verdicts_sha256": "1" * 64, "bars_sha256": sha_file(files.bars),
              "counts": {"graded": 20, "agreed": 20, "disagreed": 0, "verdicts": 22}, "disagreements": [],
              "bars": []}
    (results / f"calibration-{JUDGE_PROMPT}-{syn.NOW_STAMP}.json").write_text(
        json.dumps(forged, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    monkeypatch.chdir(work)
    assert calibration.calibrated(results, **current_judge()) is False


def _grades_absent(grades: Path, _verdicts: Path) -> None:
    grades.unlink()


def _grades_changed(grades: Path, _verdicts: Path) -> None:
    lines = read_jsonl(grades)
    lines[0]["faithfulness"] = "fail" if lines[0]["faithfulness"] != "fail" else "pass"
    grades.write_text("".join(json.dumps(g) + "\n" for g in lines), encoding="utf-8")


def _verdicts_absent_beside(_grades: Path, verdicts: Path) -> None:
    verdicts.unlink()


def _verdicts_changed(_grades: Path, verdicts: Path) -> None:
    verdicts.write_bytes(verdicts.read_bytes() + b"\n")


COMMITTED_MISMATCH: dict[str, Callable[[Path, Path], None]] = {
    "grades_file_absent": _grades_absent,
    "grades_file_differs": _grades_changed,
    "verdicts_file_absent": _verdicts_absent_beside,
    "verdicts_file_differs": _verdicts_changed,
}


@pytest.mark.parametrize("case", sorted(COMMITTED_MISMATCH))
def test_calibrated_false_when_the_committed_files_do_not_match_the_result(
        tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch, case: str):
    files = cal_files(tmp_path / "cal", agreeing(20))
    code, _out, _result = calibrate(files, capsys)
    assert code == EXIT_PASS
    work = tmp_path / "work"
    grades, verdicts = commit_at_default_paths(work, files)
    COMMITTED_MISMATCH[case](grades, verdicts)
    monkeypatch.chdir(work)
    assert calibration.calibrated(files.results, **current_judge()) is False


@pytest.mark.parametrize("case", sorted(COMMITTED_MISMATCH))
def test_calibrated_false_when_the_explicit_files_do_not_match_the_result(
        tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch, case: str):
    files = cal_files(tmp_path / "cal", agreeing(20))
    code, _out, _result = calibrate(files, capsys)
    assert code == EXIT_PASS
    work = tmp_path / "work"
    grades, verdicts = commit_at_default_paths(work, files)
    COMMITTED_MISMATCH[case](grades, verdicts)
    elsewhere = tmp_path / "elsewhere"
    commit_at_default_paths(elsewhere, files)  # matching files at the defaults must not rescue it
    monkeypatch.chdir(elsewhere)
    assert calibrated_with(files.results, grades=grades, verdicts=verdicts) is False


@pytest.mark.parametrize("field", ["model", "prompt_version", "prompt_sha256", "effort"])
def test_calibrated_false_for_any_other_judge(tmp_path: Path, capsys, field: str):
    files = cal_files(tmp_path, agreeing(20))
    calibrate(files, capsys)
    other = dict(current_judge(), **{field: {"model": "claude-sonnet-5-5", "prompt_version": "judge_v2",
                                             "prompt_sha256": "0" * 64, "effort": "high"}[field]})
    assert calibration.calibrated(files.results, **other) is False


def test_calibrated_false_after_a_failing_calibration(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(17))
    code, _out, _result = calibrate(files, capsys)
    assert code == EXIT_SHORT
    assert calibration.calibrated(files.results, **current_judge()) is False


def test_calibrated_false_with_no_result(tmp_path: Path):
    (tmp_path / "results").mkdir()
    assert calibration.calibrated(tmp_path / "results", **current_judge()) is False


def test_calibrated_ignores_other_result_kinds(tmp_path: Path):
    results = tmp_path / "results"
    results.mkdir()
    fake = {"version": 1, "kind": "summaries", "pass": True, "judge_model": judge.MODEL,
            "judge_prompt_version": judge.PROMPT_VERSION, "judge_prompt_sha256": sha_file(RUBRIC),
            "judge_effort": judge.EFFORT}
    (results / f"summaries-heldout-x-y-{syn.NOW_STAMP}.json").write_text(json.dumps(fake), encoding="utf-8")
    assert calibration.calibrated(results, **current_judge()) is False


# --- small contract units -------------------------------------------------------------------------------------


def test_summary_sha256_matches_the_contract_formula():
    for h, s, w in (("a headline", "a summary", "a why"), ("é headline", "ü summary", None)):
        assert calibration.summary_sha256(h, s, w) == my_summary_sha256(h, s, w)


def test_verdicts_path_and_result_path():
    assert calibration.verdicts_path("judge_v1") == Path("pipeline/eval/calibration/verdicts-judge_v1.jsonl")
    assert calibration.result_path(Path("eval/results"), "judge_v1", syn.NOW_STAMP) == \
        Path(f"eval/results/calibration-judge_v1-{syn.NOW_STAMP}.json")


def test_pick_rows_dev_only_on_hosts_in_label_id_order():
    rows = [syn.make_row(n, "in") for n in names("p", 6)] + [syn.make_row(n, "in", host=SECOND_HOST)
                                                             for n in names("q", 3)]
    held = frozenset({rows[1].id, rows[4].id})
    got = calibration.pick_rows(rows, held, [syn.HOST])
    want = sorted((r for r in rows[:6] if r.id not in held), key=lambda r: r.id)
    assert [r.id for r in got] == [r.id for r in want]


# --- readings awaiting his card (isolated: he may change them) ----------------------------------------------


def _og(g: str, f: str) -> calibration.OwnerGrade:
    return calibration.OwnerGrade(story_id="sid", label_id="lid", summary_sha256="h",
                                  groundedness=cast("Grade", g), faithfulness=cast("Grade", f))


def _sv(g: str, f: str) -> calibration.StrippedVerdict:
    return calibration.StrippedVerdict(story_id="sid", summary_sha256="h", judge_model=JUDGE_MODEL,
                                       judge_prompt_version=JUDGE_PROMPT, judge_prompt_sha256="x",
                                       judge_effort=JUDGE_EFFORT, groundedness=cast("Grade", g),
                                       faithfulness=cast("Grade", f), issues=())


def test_reading_agrees_is_fail_versus_not_fail_on_both_items():
    """Kirushanth's card, 13 Dec, "Judge gates major issues only": only the major line counts."""
    assert calibration.agrees(_og("pass", "pass"), _sv("pass", "pass")) is True
    assert calibration.agrees(_og("minor", "fail"), _sv("minor", "fail")) is True
    assert calibration.agrees(_og("pass", "pass"), _sv("pass", "minor")) is True  # pass against minor
    assert calibration.agrees(_og("minor", "pass"), _sv("pass", "pass")) is True
    assert calibration.agrees(_og("minor", "minor"), _sv("pass", "pass")) is True
    assert calibration.agrees(_og("fail", "minor"), _sv("fail", "pass")) is True
    assert calibration.agrees(_og("pass", "minor"), _sv("pass", "fail")) is False  # minor against fail
    assert calibration.agrees(_og("fail", "pass"), _sv("minor", "pass")) is False  # fail against minor
    assert calibration.agrees(_og("fail", "fail"), _sv("pass", "minor")) is False
    assert calibration.agrees(_og("pass", "pass"), _sv("fail", "pass")) is False  # one item differs


def agrees_exactly(owner: calibration.OwnerGrade, verdict: calibration.StrippedVerdict) -> bool:
    """`calibration.agrees_exactly` (README, 13 Dec); looked up loosely so the red tests type-check."""
    fn = cast("Callable[..., bool]", getattr(calibration, "agrees_exactly"))  # noqa: B009
    return fn(owner, verdict)


def test_reading_agrees_exactly_is_the_superseded_full_scale_rule():
    """The old rule, kept for the `exact_agreed` count: both items equal on pass/minor/fail."""
    assert agrees_exactly(_og("pass", "pass"), _sv("pass", "pass")) is True
    assert agrees_exactly(_og("minor", "fail"), _sv("minor", "fail")) is True
    assert agrees_exactly(_og("pass", "pass"), _sv("pass", "minor")) is False
    assert agrees_exactly(_og("minor", "pass"), _sv("pass", "pass")) is False
    assert agrees_exactly(_og("fail", "pass"), _sv("minor", "pass")) is False


def test_reading_pass_against_minor_is_agreement_in_calibrate(tmp_path: Path, capsys):
    """Three summaries he passed that the judge marks minor on both items: all agree under R1, so
    20 of 20; the exact and lenient counts see the 3 as misses."""
    pairs = [(PP, PP)] * 17 + [(PP, ("minor", "minor"))] * 3
    files = cal_files(tmp_path, pairs)
    code, out, result = calibrate(files, capsys)
    assert code == EXIT_PASS
    assert out == f"pass {files.result_path}\n"
    assert result is not None and result["pass"] is True
    assert result["counts"] == {"graded": 20, "agreed": 20, "disagreed": 0, "verdicts": 22}
    assert result["disagreements"] == []
    assert result["metrics"]["exact_agreed"] == 17
    assert result["metrics"]["lenient_agreed"] == 17
    assert result["metrics"]["per_item"]["groundedness"]["agreed"] == 20
    assert result["metrics"]["per_item"]["faithfulness"]["agreed"] == 20
    assert bar(result, "agree_min")["value"] == 20


def test_reading_exact_misses_alone_never_fail_the_calibration(tmp_path: Path, capsys):
    """6 of 20 differ only on pass against minor (as many as on his real grades): exact 14, agreed 20."""
    pairs = ([(PP, PP)] * 14 + [(("minor", "pass"), PP)] * 2 + [(PP, ("pass", "minor"))] * 3
             + [(("minor", "minor"), ("minor", "pass"))])
    files = cal_files(tmp_path, pairs)
    code, _out, result = calibrate(files, capsys)
    assert code == EXIT_PASS
    assert result is not None
    assert (result["counts"]["agreed"], result["metrics"]["exact_agreed"]) == (20, 14)


def test_reading_minor_against_fail_is_a_disagreement_in_calibrate(tmp_path: Path, capsys):
    pairs = [(PP, PP)] * 17 + [(("pass", "minor"), ("pass", "fail"))] * 3
    files = cal_files(tmp_path, pairs)
    code, out, result = calibrate(files, capsys)
    assert code == EXIT_SHORT
    assert result is not None and result["counts"]["agreed"] == 17
    assert "agree_min" in out
    assert all(d["items"] == ["faithfulness"] for d in result["disagreements"])
    assert result["metrics"]["lenient_agreed"] == 20  # the misses are all on the minor/major line


def test_reading_one_item_differing_makes_the_summary_disagree(tmp_path: Path, capsys):
    pairs = [(PP, PP)] * 17 + [(PP, ("fail", "pass"))] * 3
    files = cal_files(tmp_path, pairs)
    code, _out, result = calibrate(files, capsys)
    assert code == EXIT_SHORT
    assert result is not None and result["counts"]["agreed"] == 17
    assert result["metrics"]["per_item"]["faithfulness"]["agreed"] == 20


def test_reading_rule_is_named_major_issues_match_in_the_result(tmp_path: Path, capsys):
    files = cal_files(tmp_path, agreeing(20))
    _code, _out, result = calibrate(files, capsys)
    assert calibration.RULE == "major_issues_match"
    assert result is not None and result["rule"] == "major_issues_match"


def test_reading_a_result_under_the_old_rule_no_longer_calibrates_the_judge(tmp_path: Path, capsys,
                                                                            monkeypatch: pytest.MonkeyPatch):
    """A genuine passing result, its committed files matching, rewritten to the superseded rule name:
    `calibrated(...)` ignores it (another `rule`), so a new calibration result is needed."""
    files = cal_files(tmp_path / "cal", agreeing(20))
    code, _out, result = calibrate(files, capsys)
    assert code == EXIT_PASS and result is not None
    work = tmp_path / "work"
    commit_at_default_paths(work, files)
    monkeypatch.chdir(work)
    assert calibration.calibrated(files.results, **current_judge()) is True
    result["rule"] = "both_items_equal"
    files.result_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    assert calibration.calibrated(files.results, **current_judge()) is False


def test_reading_run_cap_is_1_50_for_calibration_bundle_only():
    assert calibration.RUN_CAP_USD == pytest.approx(1.50)
    assert meter.RUN_CAP_USD == pytest.approx(1.0)  # the daily run, score and summaries keep $1


def test_reading_run_cap_lets_a_1_12_bundle_through(tmp_path: Path, capsys):
    """About $0.05 a judge call (7K input at $4/M, 1.1K output at $20/M): 22 calls, about $1.10,
    over the $1 cap and inside $1.50."""
    sc = build(tmp_path)
    judge_usage = dict(USAGE, input_tokens=7_000, output_tokens=1_100)
    for name in sc.order():
        sc.write_judge(name, usage=judge_usage)
    code, out = make_bundle(sc, capsys)
    assert code == EXIT_PASS, out
    assert 1.0 < bundle_manifest(sc)["cost"]["usd"] < 1.5


def test_reading_grades_path_is_config_testset_calibration_grades(tmp_path: Path, capsys,
                                                                  monkeypatch: pytest.MonkeyPatch):
    assert calibration.GRADES_PATH == Path("config/testset/calibration_grades.jsonl")
    sc = build(tmp_path)
    seed = make_seed(sc, capsys)
    write_answers(sc, all_pass_answers(seed))
    work = tmp_path / "work"
    (work / "config" / "testset").mkdir(parents=True)
    monkeypatch.chdir(work)
    argv = sc.import_argv()
    i = argv.index("--grades-out")
    del argv[i:i + 2]  # the default grades path, relative to the working folder
    code, out = run(argv, capsys)
    assert code == EXIT_PASS, out
    assert len(read_jsonl(work / "config" / "testset" / "calibration_grades.jsonl")) == 20


def test_reading_hosts_are_every_dev_half_article_host():
    # LOCKED_HOSTS is calibration.HOSTS as the module was imported (the autouse fixture patches it).
    # Was "The Hindu and Mint only"; changed with the paywall fallback (pending his card, 11 Dec).
    assert set(LOCKED_HOSTS) == {"www.thehindu.com", "www.livemint.com", "www.bbc.co.uk", "arstechnica.com"}
    hosts = ("www.thehindu.com", "www.livemint.com", "www.bbc.co.uk", "arstechnica.com")
    rows = [syn.make_row(f"hostrow{names('', i + 1)[-1]}", "in", host=h) for i, h in enumerate(hosts)]
    got = calibration.pick_rows(rows, frozenset(), LOCKED_HOSTS)
    assert sorted(r.id for r in got) == sorted(r.id for r in rows[:4])
