"""O8-4, and O8-5's `if:` conditions: checks on `.github/workflows/morning.yml` (Role: test-author).

Contract: pipeline/README.md, "Morning check (issue O8)". The file reader, the `if:` evaluator and the bash
runner are test_watchdog.py's, loaded as a private copy pointed at morning.yml. Steps run under bash with
`git`, `date`, `python`, `node`, `npm`, `npx`, `curl` and `sleep` stubbed: no network, a fixed clock, no waiting.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from ops.guard_cli import LIVE_KEY

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
WORKFLOW = WORKFLOWS / "morning.yml"
SITE = "https://newspaper-6e7.pages.dev"
TODAY = "2026-12-28"
FIXED_NOW = f"{TODAY}T06:57:09+05:30"
PING_ID = "11111111-2222-4333-8444-555555555555"
PING_URL = f"https://hc-ping.example.test/{PING_ID}"
RESPONSE = "PING-RESPONSE-MARKER"
MAIN = "refs/heads/main"


def _reader() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_o8_reader", Path(__file__).with_name("test_watchdog.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def raw() -> str:
    if not WORKFLOW.is_file():
        pytest.fail(".github/workflows/morning.yml does not exist yet (O8)", pytrace=False)
    return WORKFLOW.read_text(encoding="utf-8")


w: Any = _reader()
w.raw = raw  # every reader function in the copy goes through raw()


# ================================================================ helpers


def needs_ctx(ref: str = MAIN, live_var: str = "true", **jobs: tuple[str, dict[str, str]]) -> dict[str, Any]:
    ctx = w.base_ctx(event="workflow_dispatch", ref=ref, daily_live=live_var)
    ctx["secrets.HEALTHCHECK_URL"] = PING_URL
    for name, (result, outputs) in jobs.items():
        ctx[f"needs.{name}.result"] = result
        for key, value in outputs.items():
            ctx[f"needs.{name}.outputs.{key}"] = value
    return ctx


def starts(name: str, ctx: dict[str, Any], *results: str) -> bool:
    """Would GitHub start this job? `results` are its needs' results; success() needs all of them to be success."""
    status = "success"
    for r in results:
        if r != "success":
            status = r if status != "failure" else status
    return bool(w.condition(w.job(name).keys.get("if"), w.Scenario(dict(ctx), status)))


def needs(name: str) -> set[str]:
    j = w.job(name)
    text = " ".join([j.keys.get("needs", ""), *j.blocks.get("needs", [])])
    return set(re.findall(r"[A-Za-z_][\w-]*", text))


@dataclass
class Walk:
    status: str
    outputs: dict[str, str]
    log: str
    summary: str
    calls: list[tuple[str, list[str]]]
    data_checked_out: bool

    def of(self, name: str) -> list[list[str]]:
        return [argv for tool, argv in self.calls if tool.startswith(name)]


def is_data_checkout(step: Any) -> bool:
    return step.uses.startswith("actions/checkout@") and step.with_.get("ref", "") in ("data", "refs/heads/data")


def walk(r: Any, name: str, ctx: dict[str, Any]) -> Walk:
    """Run a job's steps in order, honouring `if:`, step outputs and `continue-on-error`. Actions are assumed to
    pass; installs are skipped."""
    sc = w.Scenario(dict(ctx))
    log, summary, checked_out = "", "", False
    calls: list[tuple[str, list[str]]] = []
    for step in w.job(name).steps:
        ran = w.condition(step.fields.get("if"), sc)
        outcome = "success" if ran else "skipped"
        if ran and is_data_checkout(step):
            checked_out = True
            (r.workspace / step.with_.get("path", "")).mkdir(parents=True, exist_ok=True)
        if ran and step.run is not None and not re.search(r"\bpip3?\s+install\b", w.strip_run(step)):
            got = r.run(step, sc.ctx)
            log += got.stdout + got.stderr
            summary = got.summary
            calls += [(tool, argv) for tool, argvs in got.calls.items() for argv in argvs]
            outcome = "success" if got.code == 0 else "failure"
            if step.id:
                for key, value in got.outputs.items():
                    sc.ctx[f"steps.{step.id}.outputs.{key}"] = value
        swallowed = step.fields.get("continue-on-error") == "true"
        if step.id:
            sc.ctx[f"steps.{step.id}.outcome"] = outcome
            sc.ctx[f"steps.{step.id}.conclusion"] = "success" if swallowed and outcome == "failure" else outcome
        if outcome == "failure" and not swallowed:
            sc.status = "failure"
    outputs = {k: w.interpolate(v, sc) for k, v in w.job_mapping(w.job(name), "outputs").items()}
    return Walk(sc.status, outputs, log, summary, calls, checked_out)


def walk_check(tmp: Path, line: str, code: int, branch: int = 0) -> Walk:
    """The `check` job with `pipeline.morning` stubbed; `branch` is `git ls-remote`'s exit code."""
    python = (f'if [ "$1 $2" = "-m pipeline.morning" ]; then printf "%s\\n" "{line}"; exit {code}; fi\n'
              + w.REAL_PYTHON)
    r = w.Runner(tmp, {"git": w.git_stub(branch), "date": w.date_stub(FIXED_NOW), "python": python,
                       "python3": python})
    (r.workspace / "config").mkdir()
    (r.workspace / "config" / "known-gaps.txt").write_text("")
    return walk(r, "check", r.ctx(event="workflow_dispatch", daily_live="true"))


def morning_args(got: Walk) -> list[str]:
    calls = [argv for argv in got.of("python") if argv[:2] == ["-m", "pipeline.morning"]]
    assert len(calls) == 1, f"pipeline.morning runs once: {got.calls} {got.log}"
    return calls[0]


# ================================================================ O8-4: trigger and shape


def test_o8_4_the_only_trigger_is_a_dispatch_without_inputs() -> None:
    events = w.events()
    assert set(events) == {"workflow_dispatch"}, sorted(events)
    assert not re.search(r"\binputs\b", w.code()), "no dispatch inputs"


def test_o8_4_jobs_needs_runners_and_timeouts() -> None:
    assert set(w.jobs()) == {"check", "browser", "ping", "report"}  # O9 adds report
    assert needs("check") == set()
    assert needs("browser") == {"check"}
    assert needs("ping") == {"check", "browser"}
    for name, minutes in (("check", "5"), ("browser", "10"), ("ping", "5")):
        assert w.job(name).keys.get("runs-on") == "ubuntu-latest", name
        assert w.job(name).keys.get("timeout-minutes") == minutes, name


def test_o8_4_permissions_are_contents_read_with_no_environment_or_concurrency() -> None:
    inline, body = w.top_level().get("permissions", ("missing", []))
    assert not w.strip_comment(inline).strip() and w.mapping(body) == {"contents": "read"}
    for name, j in w.jobs().items():
        assert "permissions" not in j.keys or name == "report", name  # O9: report's are in test_o9_workflows.py
    assert not re.search(r"^\s*(environment|concurrency)\s*:", w.code(), re.M)


def test_o8_4_actions_are_pinned_as_in_watchdog_and_daily_and_keep_no_credentials() -> None:
    known = {pin for f in ("watchdog.yml", "daily.yml")
             for pin in re.findall(r"uses:\s*([\w./-]+@[0-9a-f]{40})", (WORKFLOWS / f).read_text(encoding="utf-8"))}
    used = [s for j in w.jobs().values() for s in j.steps if s.uses]
    assert used
    for s in used:
        assert s.uses in known, s.label
    assert w.checkouts()
    for s in w.checkouts():
        assert s.with_.get("persist-credentials") == "false", s.label


def test_o8_4_no_expression_inside_any_run_script() -> None:
    for j in w.jobs().values():
        for s in w.run_steps(j):
            assert "${{" not in s.run, s.label


# ================================================================ O8-4: when each job runs


def test_o8_4_check_runs_only_on_main_and_only_when_daily_live_is_true() -> None:
    assert starts("check", needs_ctx())
    for value in ("", "false", "1"):
        assert not starts("check", needs_ctx(live_var=value)), f"DAILY_LIVE={value!r}"
    assert not starts("check", needs_ctx(ref="refs/heads/feature"))


@pytest.mark.parametrize("check", ["success", "failure", "cancelled", "skipped"])
@pytest.mark.parametrize("browser", ["success", "failure", "cancelled", "skipped"])
def test_o8_4_ping_runs_on_main_whatever_the_checks_result(check: str, browser: str) -> None:
    for live_var in ("true", "false", ""):  # off: both checks are skipped, and it still pings
        ctx = needs_ctx(live_var=live_var, check=(check, {}), browser=(browser, {}))
        assert starts("ping", ctx, check, browser), f"DAILY_LIVE={live_var!r}"
    ctx = needs_ctx(ref="refs/heads/feature", check=(check, {}), browser=(browser, {}))
    assert not starts("ping", ctx, check, browser), "never off main"


# ================================================================ O8-4: the check job


def test_o8_4_check_passes_the_clock_data_site_and_gaps(tmp_path: Path) -> None:
    got = walk_check(tmp_path, f"ok {TODAY}", 0)
    args = morning_args(got)
    assert w.flag(args, "--now") == FIXED_NOW
    assert (w.flag(args, "--site") or "").rstrip("/") == SITE
    assert (w.flag(args, "--gaps") or "").endswith("config/known-gaps.txt")
    path = next(s for s in w.job("check").steps if is_data_checkout(s)).with_["path"]
    assert (w.flag(args, "--data") or "").rstrip("/").endswith(path)
    assert got.data_checked_out


def test_o8_4_a_missing_data_branch_is_an_empty_folder(tmp_path: Path) -> None:
    got = walk_check(tmp_path, "data-lost 2026-12-19", 1, branch=2)
    assert not got.data_checked_out
    folder = w.flag(morning_args(got), "--data")
    assert folder and folder.startswith("/"), folder
    assert Path(folder).is_dir() and not list(Path(folder).iterdir())


def test_o8_4_a_failed_probe_fails_the_check(tmp_path: Path) -> None:
    got = walk_check(tmp_path, f"ok {TODAY}", 0, branch=128)
    assert got.status == "failure"
    assert not [a for a in got.of("python") if "pipeline.morning" in a], "no verdict on data it couldn't read"


@pytest.mark.parametrize(
    ("line", "code", "live"),
    [
        (f"ok {TODAY}", 0, "true"),
        (f"edition-not-live {TODAY}", 1, "false"),
        ("data-lost 2026-12-20, 2026-12-22", 1, "true"),
        (f"edition-not-live {TODAY}; data-lost 2026-12-20", 1, "false"),
    ],
)
def test_o8_4_check_reports_line_code_and_live_and_fails_unless_ok(
    tmp_path: Path, line: str, code: int, live: str
) -> None:
    got = walk_check(tmp_path, line, code)
    assert got.status == ("success" if code == 0 else "failure"), got.log
    assert got.outputs.get("line") == line
    assert got.outputs.get("code") == str(code)
    assert (got.outputs.get("live") == "true") == (live == "true"), got.outputs
    assert line in got.summary


def test_o8_4_a_crashed_check_fails(tmp_path: Path) -> None:
    got = walk_check(tmp_path, "", 2)
    assert got.status == "failure"
    assert got.outputs.get("code") == "2"


# ================================================================ O8-5: the browser job


@pytest.mark.parametrize(
    ("result", "outputs", "runs"),
    [
        ("success", {"live": "true"}, True),
        ("failure", {"live": "true"}, True),  # data lost, but the edition is live
        ("failure", {"live": "false"}, False),
        ("failure", {}, False),  # the check broke before it had a verdict
        ("skipped", {}, False),  # DAILY_LIVE is off
    ],
)
def test_o8_5_browser_runs_only_when_the_edition_is_live(result: str, outputs: dict[str, str], runs: bool) -> None:
    assert starts("browser", needs_ctx(check=(result, outputs)), result) is runs


def test_o8_5_browser_installs_webkit_and_checks_the_live_app(tmp_path: Path) -> None:
    steps = w.run_steps(w.job("browser"))
    text = [w.joined(w.strip_run(s)) for s in steps]
    ci = next((i for i, t in enumerate(text) if re.search(r"\bnpm\s+(--prefix\s+\S+\s+)?ci\b", t)), None)
    webkit = next((i for i, t in enumerate(text) if re.search(r"playwright\s+install\b.*\bwebkit\b", t)), None)
    check = next((i for i, t in enumerate(text) if "live-check.mjs" in t), None)
    assert ci is not None and webkit is not None and check is not None, text
    assert ci <= webkit <= check
    assert "PW_BROWSER" not in w.job("browser").code, "the default browser, WebKit"
    assert "continue-on-error" not in w.job("browser").code

    r = w.Runner(tmp_path, {"npm": "exit 0\n", "npx": "exit 0\n", "node": "echo app-wont-open: x; exit 1\n"})
    (r.workspace / "app" / "scripts").mkdir(parents=True)
    got = r.run(steps[check], needs_ctx(check=("success", {"live": "true"})))
    assert len(got.calls["node"]) == 1, got.calls
    script, url = got.calls["node"][0]
    assert script.endswith("scripts/live-check.mjs") and url.rstrip("/") == SITE
    assert got.code != 0, "a failing live check fails the job"


def test_o8_5_browser_runs_npm_ci_in_app() -> None:
    j = w.job("browser")
    step = next((s for s in w.run_steps(j) if re.search(r"\bnpm\b.*\bci\b", w.strip_run(s))), None)
    assert step is not None, "an `npm ci` step"
    defaults = re.search(r"working-directory:\s*(\S+)", "\n".join(j.blocks.get("defaults", [])))
    where = step.fields.get("working-directory") or (defaults.group(1) if defaults else "")
    inline = re.search(r"\bcd\s+(?:\./)?app\b|--prefix[ =](?:\./)?app\b", w.strip_run(step))
    assert where.strip("'\"./") == "app" or inline, step.label


# ================================================================ O8-4: the ping

# A curl that acts out FAILS failing tries (HTTP 503) and then a 200, honouring the flags that matter here:
# --retry, -f, -s, -S, -v, -o, -w. It logs the URL it was given and the tries it made.
CURL = r'''
import json, os, re, sys
state, fails = sys.argv[1], int(sys.argv[2])
args, i = sys.argv[3:], 0
VALUED = {"-o": "o", "--output": "o", "-w": "w", "--write-out": "w", "-m": "", "--max-time": "", "--retry": "retry",
          "--retry-delay": "", "--retry-max-time": "", "--connect-timeout": "", "-X": "", "--request": "", "-K": "K",
          "--config": "K", "-A": "", "--user-agent": "", "-H": "", "--header": "", "-d": "", "--data": "",
          "--data-raw": "", "--url": "url", "--proto": "", "-D": "", "--stderr": "stderr"}
LONG = {"--fail": "f", "--fail-with-body": "f", "--silent": "s", "--show-error": "S", "--verbose": "v",
        "--location": "L", "--retry-all-errors": "", "--retry-connrefused": ""}
got, flags = {}, set()
while i < len(args):
    a = args[i]
    if a.startswith("--") and "=" in a:
        a, args[i + 1 : i + 1] = a.split("=", 1)[0], [a.split("=", 1)[1]]
    if a in VALUED:
        i += 1
        got[VALUED[a]] = args[i]
    elif a in LONG:
        flags.add(LONG[a])
    elif re.fullmatch(r"-[A-Za-z]{2,}", a):
        for n, c in enumerate(a[1:]):
            if "-" + c in VALUED:
                rest = a[n + 2 :]
                if not rest:
                    i += 1
                    rest = args[i]
                got[VALUED["-" + c]] = rest
                break
            flags.add(c)
    elif a.startswith("-"):
        flags.add(a[1:])
    else:
        got["url"] = a
    i += 1
if "K" in got:
    text = sys.stdin.read() if got["K"] == "-" else open(got["K"]).read()
    found = re.search(r'url\s*=?\s*"?([^"\s]+)', text)
    got["url"] = found.group(1) if found else ""
log = json.load(open(state)) if os.path.exists(state) else {"tries": 0, "urls": []}
log["urls"].append(got.get("url", ""))
ok = False
for _ in range(1 + int(got.get("retry", "0"))):
    log["tries"] += 1
    ok = log["tries"] > fails
    if "v" in flags:
        print("> GET", got.get("url"), file=sys.stderr)
    if ok:
        break
json.dump(log, open(state, "w"))
body = "@RESPONSE@"
if ok or "f" not in flags:
    if "o" in got and got["o"] != "-":
        open(got["o"], "a").write(body)
    else:
        print(body)
elif "s" not in flags or "S" in flags:
    print("curl: (22) The requested URL returned error: 503", file=sys.stderr)
if "w" in got:
    print(got["w"].replace("%{url_effective}", got.get("url", "")).replace("%{url}", got.get("url", "")))
sys.exit(0 if ok or "f" not in flags else 22)
'''.replace("@RESPONSE@", RESPONSE)


def ping_step() -> Any:
    steps = w.job("ping").steps
    assert len(steps) == 1 and steps[0].run is not None, f"one run step: {[s.label for s in steps]}"
    return steps[0]


def run_ping(tmp: Path, fails: int = 0, secret: str | None = PING_URL) -> tuple[Any, dict[str, Any]]:
    (tmp / "curl.py").write_text(CURL)
    state = tmp / "curl.json"
    r = w.Runner(tmp, {"curl": f'exec "{sys.executable}" -I "{tmp / "curl.py"}" "{state}" {fails} "$@"\n',
                       "sleep": "exit 0\n"})
    ctx = needs_ctx(check=("failure", {"live": "false"}), browser=("skipped", {}))
    if secret is None:
        del ctx["secrets.HEALTHCHECK_URL"]
    ran = r.run(ping_step(), ctx)
    return ran, json.loads(state.read_text()) if state.exists() else {"tries": 0, "urls": []}


def assert_nothing_leaked(ran: Any) -> None:
    seen = ran.stdout + ran.stderr + ran.summary + "".join(ran.outputs.values())
    assert PING_ID not in seen and PING_URL not in seen, "the ping URL was printed"
    assert RESPONSE not in seen, "the response was printed"


def test_o8_4_the_only_secret_is_healthcheck_url_in_the_ping_steps_env() -> None:
    assert re.findall(r"\bsecrets\b[^\s}]*", w.code()) == ["secrets.HEALTHCHECK_URL"]
    assert "secrets.HEALTHCHECK_URL" in ping_step().env.get("HEALTHCHECK_URL", "")
    for name, j in w.jobs().items():
        if name != "report":  # O9: report reads issue comments with the run's own token
            assert not re.search(r"GITHUB_TOKEN|github\.token|\btoken\s*:", j.code), name
    assert not LIVE_KEY.search(raw())


def test_o8_4_ping_runs_no_action_repo_npm_or_python_code() -> None:
    step = ping_step()
    assert not step.uses
    banned = r"\b(npm|npx|node|python3?|pip3?|git|gh|wget|bash|sh|eval|source)\b|(^|\s)\./"
    found = re.search(banned, w.strip_run(step), re.M)
    assert not found, found


def test_o8_4_ping_calls_the_secret_url_once_when_it_answers(tmp_path: Path) -> None:
    ran, curl = run_ping(tmp_path)
    assert ran.code == 0, ran.stderr
    assert curl == {"tries": 1, "urls": [PING_URL]}, "one plain ping, also after a failed check"
    assert_nothing_leaked(ran)


def test_o8_4_ping_tries_again_after_a_failed_try(tmp_path: Path) -> None:
    ran, curl = run_ping(tmp_path, fails=2)
    assert ran.code == 0, ran.stderr
    assert curl["tries"] == 3 and set(curl["urls"]) == {PING_URL}
    assert_nothing_leaked(ran)


def test_o8_4_ping_stops_after_three_tries_and_prints_neither_url_nor_response(tmp_path: Path) -> None:
    ran, curl = run_ping(tmp_path, fails=99)
    assert curl["tries"] == 3
    assert_nothing_leaked(ran)


def test_o8_4_ping_with_the_secret_unset_warns_and_passes(tmp_path: Path) -> None:
    ran, curl = run_ping(tmp_path, secret=None)
    assert ran.code == 0, ran.stderr
    assert "::warning::" in ran.stdout
    assert curl["tries"] == 0
