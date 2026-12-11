"""Deploy the site to Cloudflare Pages: the built app plus the newest version of every edition
(issue O1; TDD section 2 "data branch", section 4 "Pages path and version pinning", section 6 "One
deploy holds everything", section 8, section 9 "Hosting token misused", section 10 "Cloudflare Pages
deploy", section 13 secrets; docs/decisions.md "hosting on Cloudflare Pages via Direct Upload ...
every deploy carries every edition; the default `pages.dev` address").

Workflows call this module directly, `python -m pipeline.deploy ...` (owner's card, 10 Dec;
docs/decisions.md): there is no `ops/deploy.sh`. TDD section 6's "one script" is this module.

How it works (the contract pipeline/tests/test_deploy.py is written from):

- **Two steps, one command.** `build_site` lays out the exact tree to upload in a fresh folder,
  with no network; `deploy` hands that folder to an `Uploader`. The CLI runs both. Building the
  app itself (`cd app && npm ci && npm run build`, which writes `app/dist/`) is the workflow's
  step before this one, from `main` (TDD section 6); this module only reads the built folder.
- **Inputs.**
  - `--app-dist <dir>`: the built app (`app/dist/`). It must exist, hold `index.html` at its top
    and must not hold an `editions/` folder (that name is the editions' alone).
  - `--editions <dir>`: the `data` branch's `editions/` folder (`./data/editions/` in the daily
    job; a fixture folder with the sample edition for previews and tests). It must exist, even
    when empty, so a missing `data` checkout can never deploy a site with no editions (a Pages
    deploy replaces the whole site). Only files named `<YYYY-MM-DD>.v<n>.json` (`n` a whole
    number from 1, no leading zero; `EDITION_NAME`) directly in it are editions; anything else
    there (other names, sub-folders) is ignored and logged once per name.
  - `--out <dir>`: the site folder to write. It must not exist or be empty.
  - `--project <name>`: the Pages project name. Not a secret. Its address is `<subdomain>.pages.dev`,
    and the subdomain can differ from the name (project `newspaper` is `newspaper-6e7.pages.dev`).
  - `--branch <name>`: the Pages branch. `PRODUCTION_BRANCH` (`main`) is production and also needs
    `--production`; any other name is a preview (TDD section 9: previews always deploy with a
    non-production branch name). `--production` with any other branch is a usage error.
  - Environment (real uploads only, never in a dry run): `CLOUDFLARE_API_TOKEN` (Account,
    Cloudflare Pages, Edit) and `CLOUDFLARE_ACCOUNT_ID` (TDD section 13). Never logged, never
    passed on a command line, never written to a file.
- **What is uploaded** (`build_site`). Exactly:
  1. every regular file under `--app-dist`, at the same relative path (`index.html`, `assets/...`,
     the service worker, the manifest, `_headers`, `icon.svg`), bytes unchanged;
  2. for each date with at least one edition file, the highest version (by number, so v10 beats
     v9) copied, bytes unchanged, to `editions/<YYYY-MM-DD>.json` (TDD section 4: Pages serves the
     newest version of each date at `/editions/<date>.json`; app/src/load.ts `editionUrl`).
  Every date ever published is carried, not just today's ("every deploy carries every edition").
- **What is never uploaded.** Anything from the `data` branch except the chosen edition files:
  no `runs/` folder (state, `score.jsonl`, `summary.jsonl`, `log.jsonl`, `cost.jsonl`), no
  `feed-health.json`, no article text, no `.v<n>`-named file (older versions stay in git only),
  no file outside the two input folders. Symbolic links in either input are refused, never
  followed. No secret is ever in the tree.
- **Checks before anything is written or uploaded** (`SiteError`, exit `EXIT_BAD_INPUT`):
  missing or non-folder `--app-dist` / `--editions`; no `index.html`; `editions/` inside the app
  build; `--out` exists and is not empty; a symlink in either input; the chosen (newest) file of a
  date that is not valid JSON, fails `pipeline.edition.validate_edition`, or whose
  `edition_date` / `edition_version` don't match its file name; no edition files at all, unless
  `allow_no_editions` (`--allow-no-editions`, for an app deploy before the first edition); more
  than `MAX_FILES` files or any file over `MAX_FILE_BYTES` (Cloudflare Pages Free limits, TDD
  section 14). On any of these nothing is uploaded; `--out` may hold a partial tree only if the
  failure came while copying (the size and count checks run on the inputs first).
- **Idempotence.** The same inputs give a byte-identical tree (same relative paths, same bytes).
  `build_site` never changes its inputs. Deploying the same tree again is safe: it makes a new
  Pages deployment with the same content. A rerun of the daily job after a failed upload only
  redeploys (TDD section 10); nothing here writes to the `data` branch.
- **Uploading** (`deploy`, an `Uploader`). `DryRunUploader` lists what would go up and calls no
  network and reads no secret; it is what tests and CI use (CI never reaches Cloudflare).
  `WranglerUploader` is the real one: Cloudflare's Direct Upload (TDD section 1), run as
  `npx --yes wrangler@<WRANGLER_VERSION> pages deploy <site> --project-name <project> --branch
  <branch>` (an argv list, no shell). Wrangler is pinned to an exact version and fetched by npx;
  it is not in any lockfile (owner's card, 10 Dec). The two environment variables reach it through
  `env=` only, with a `UPLOAD_TIMEOUT_SECONDS` (5 minute) timeout per try and `UPLOAD_RETRIES` (2)
  retries, `RETRY_WAIT_SECONDS` apart (TDD section 10). It returns the deployment URL parsed from
  wrangler's stdout (`... Take a peek over at <url>`, else the first `https://...pages.dev`
  address). A try that exits 0 without printing a URL counts as failed, since there is nothing for
  the PR to link. The Pages project name always comes from `--project` (workflow config), never
  from this module.
  Review of PR 101 (10 Dec): the child's environment is an allowlist (`child_env`,
  `CHILD_ENV_ALLOWLIST`), never a copy, with `WRANGLER_SEND_METRICS="false"` always set so wrangler
  never contacts sparrow.cloudflare.com; the token and account id are replaced by `***` in every
  logged line and in `UploadFailed`, which carries the last line of wrangler's output (stderr's
  when it printed any; stdout and stderr are joined as separate lines); output that isn't valid
  UTF-8 is decoded with replacement and the try counts like any other.
  The `Uploader` is passed in, so tests give a fake that records its arguments.
- **Console** (logger `pipeline.deploy`): `deploy: site <n> files, <m> editions (newest
  <YYYY-MM-DD>)`, then `deploy: dry run, nothing uploaded` or `deploy: <url>`. The last stdout line
  of a successful real upload is the deployment URL alone (for the PR's preview link).
- **Exit codes** (`main`): `EXIT_OK` 0 deployed or dry run done; `EXIT_USAGE` 2 bad arguments
  (argparse, or `--production` / branch mismatch); `EXIT_BAD_INPUT` 3 a `SiteError`, nothing
  uploaded; `EXIT_NO_CREDENTIALS` 4 a real upload without `CLOUDFLARE_API_TOKEN` or
  `CLOUDFLARE_ACCOUNT_ID`, nothing uploaded; `EXIT_UPLOAD_FAILED` 5 the upload failed after its
  retries; 1 any other error.

- **Owner step, once, before the first real upload** (the project is a new service and host, gate G7;
  agents never create it). In the Cloudflare dashboard: Workers & Pages, Create, Pages, "Use
  direct upload", project name as chosen on his card (Cloudflare picks the `<subdomain>.pages.dev`
  address from it: `newspaper` became `newspaper-6e7`),
  production branch `main`; upload nothing (cancel after naming, or upload any placeholder
  folder). Then add `CLOUDFLARE_API_TOKEN` (Account, Cloudflare Pages, Edit) and
  `CLOUDFLARE_ACCOUNT_ID` as repo secrets if `secrets-check.yml` says they are missing. This
  module never creates a project: an upload to a project that doesn't exist fails with
  `EXIT_UPLOAD_FAILED`.

CLI:

    python -m pipeline.deploy --app-dist app/dist --editions data/editions --out <dir>
        --project <name> --branch <name> [--production] [--dry-run] [--allow-no-editions]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Protocol

from pipeline.edition import validate_edition

log = logging.getLogger("pipeline.deploy")

EDITION_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})\.v([1-9]\d*)\.json$")
SITE_EDITIONS_DIR = "editions"  # served at /editions/<date>.json (TDD section 8)
PRODUCTION_BRANCH = "main"
MAX_FILES = 20_000  # Cloudflare Pages Free, files per deploy (TDD section 14)
MAX_FILE_BYTES = 25 * 1024 * 1024  # Cloudflare Pages Free, 25 MiB a file
UPLOAD_TIMEOUT_SECONDS = 300  # TDD section 10: 5 minutes
UPLOAD_RETRIES = 2  # TDD section 10
RETRY_WAIT_SECONDS = 30  # pause before each retry
# Pinned wrangler, run through npx (owner's card, 10 Dec): the latest 4.x on npm on 10 Dec 2026
# (`npm view wrangler version` and the `latest` dist-tag both gave 4.173.1). No lockfile entry.
WRANGLER_VERSION = "4.173.1"
TOKEN_ENV = "CLOUDFLARE_API_TOKEN"
ACCOUNT_ENV = "CLOUDFLARE_ACCOUNT_ID"
# The only names copied from the environment into wrangler's (`child_env`): the two credentials,
# what npx needs to find node and its cache, and the runner's proxy and CA settings. Anything else
# (ANTHROPIC_API_KEY, GITHUB_TOKEN, NODE_OPTIONS, npm_config_*) never reaches wrangler. If npx needs
# another variable on the runner, it must be added here (docs/known-limits.md, O1).
CHILD_ENV_ALLOWLIST = (
    TOKEN_ENV,
    ACCOUNT_ENV,
    "PATH",
    "HOME",
    "HTTPS_PROXY",
    "https_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "NO_PROXY",
    "no_proxy",
    "NODE_EXTRA_CA_CERTS",
    "SSL_CERT_FILE",
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_BAD_INPUT = 3
EXIT_NO_CREDENTIALS = 4
EXIT_UPLOAD_FAILED = 5


class SiteError(Exception):
    """The inputs can't make a safe site (module docstring, "Checks"); nothing was uploaded."""


class CredentialsMissing(Exception):
    """A real upload was asked for without CLOUDFLARE_API_TOKEN or CLOUDFLARE_ACCOUNT_ID."""


class UploadFailed(Exception):
    """The upload failed after its retries."""


@dataclass(frozen=True)
class EditionFile:
    """One published edition file in the `data` branch's `editions/` folder."""

    edition_date: date
    version: int
    path: Path


@dataclass(frozen=True)
class Site:
    """What `build_site` wrote: the folder, every file in it as a sorted POSIX path relative to
    it, and the version chosen for each date."""

    root: Path
    files: tuple[str, ...]
    editions: Mapping[date, int]


@dataclass(frozen=True)
class DeployResult:
    """`url` is the deployment URL, or None for a dry run."""

    url: str | None
    files: tuple[str, ...]


class Uploader(Protocol):
    def upload(self, site: Site, project: str, branch: str) -> str | None:
        """Upload `site` to Pages project `project`, branch `branch`; return the deployment URL
        (None when nothing was uploaded). Raises `CredentialsMissing` or `UploadFailed`."""
        ...


def parse_edition_name(name: str) -> tuple[date, int] | None:
    """`(date, version)` for a name matching `EDITION_NAME` with a real calendar date
    (`2026-12-11.v2.json` -> `(2026-12-11, 2)`); None for any other name."""
    m = EDITION_NAME.fullmatch(name)
    if m is None:
        return None
    try:
        day = date.fromisoformat(m.group(1))
    except ValueError:
        return None
    return day, int(m.group(2))


def find_editions(editions_dir: Path) -> list[EditionFile]:
    """Every edition file directly in `editions_dir`, sorted by date then version. Other entries
    are ignored (logged). Raises `SiteError` if `editions_dir` is missing, not a folder, or holds a
    symlink."""
    if not editions_dir.is_dir():
        raise SiteError(f"editions folder missing or not a folder: {editions_dir}")
    found: list[EditionFile] = []
    for entry in sorted(editions_dir.iterdir(), key=lambda p: p.name):
        if entry.is_symlink():
            raise SiteError(f"symbolic link in the editions folder, refused: {entry.name}")
        parsed = parse_edition_name(entry.name)
        if parsed is None or not entry.is_file():
            log.info("deploy: ignored in editions folder: %s", entry.name)
            continue
        found.append(EditionFile(parsed[0], parsed[1], entry))
    found.sort(key=lambda e: (e.edition_date, e.version))
    return found


def newest_per_date(files: Iterable[EditionFile]) -> dict[date, EditionFile]:
    """The highest version of each date, compared as numbers."""
    newest: dict[date, EditionFile] = {}
    for f in files:
        have = newest.get(f.edition_date)
        if have is None or f.version > have.version:
            newest[f.edition_date] = f
    return newest


def check_edition(edition: EditionFile) -> list[str]:
    """Every reason `edition` must not be served, one line each: not JSON, schema errors
    (`pipeline.edition.validate_edition`), or `edition_date` / `edition_version` not matching its
    file name. Empty means it may be served."""
    name = edition.path.name
    try:
        body = json.loads(edition.path.read_bytes())
    except (OSError, ValueError) as e:
        return [f"{name}: not valid JSON ({type(e).__name__})"]
    reasons = [f"{name}: {r}" for r in validate_edition(body)]
    if isinstance(body, dict):
        if body.get("edition_date") != edition.edition_date.isoformat():
            reasons.append(f"{name}: edition_date {body.get('edition_date')!r} does not match the file name")
        version = body.get("edition_version")
        if isinstance(version, bool) or version != edition.version:
            reasons.append(f"{name}: edition_version {version!r} does not match the file name")
    return reasons


def _app_files(app_dist: Path) -> list[str]:
    """Every regular file under `app_dist`, as sorted POSIX relative paths. Refuses symlinks and
    anything that isn't a regular file or a folder."""
    files: list[str] = []
    for dirpath, dirnames, filenames in os.walk(app_dist, followlinks=False):
        here = Path(dirpath)
        for name in dirnames + filenames:
            path = here / name
            rel = path.relative_to(app_dist).as_posix()
            if path.is_symlink():
                raise SiteError(f"symbolic link in the app build, refused: {rel}")
            if name in filenames and not path.is_file():
                raise SiteError(f"not a regular file in the app build, refused: {rel}")
            if name in filenames:
                files.append(rel)
    return sorted(files)


def build_site(app_dist: Path, editions_dir: Path, out: Path, *, allow_no_editions: bool = False) -> Site:
    """Write the site tree to `out` (module docstring, "What is uploaded") and return it. Raises
    `SiteError` on any check in the module docstring. No network."""
    # Checks on the inputs first: nothing is written until every one passes.
    if not app_dist.is_dir():
        raise SiteError(f"app build missing or not a folder: {app_dist}")
    if not (app_dist / "index.html").is_file() or (app_dist / "index.html").is_symlink():
        raise SiteError(f"no index.html at the top of the app build: {app_dist}")
    if (app_dist / SITE_EDITIONS_DIR).exists() or (app_dist / SITE_EDITIONS_DIR).is_symlink():
        raise SiteError(f"the app build holds an '{SITE_EDITIONS_DIR}' entry; that name is the editions' alone")
    if out.exists() or out.is_symlink():
        if out.is_symlink() or not out.is_dir():
            raise SiteError(f"--out exists and is not a folder: {out}")
        if any(out.iterdir()):
            raise SiteError(f"--out is not empty: {out}")
    app_files = _app_files(app_dist)
    chosen = newest_per_date(find_editions(editions_dir))
    reasons = [r for day in sorted(chosen) for r in check_edition(chosen[day])]
    if reasons:
        raise SiteError("newest edition refused: " + "; ".join(reasons))
    if not chosen and not allow_no_editions:
        raise SiteError(f"no edition files in {editions_dir} (use --allow-no-editions for an app-only deploy)")

    plan: dict[str, Path] = {rel: app_dist / rel for rel in app_files}
    for day in sorted(chosen):
        plan[f"{SITE_EDITIONS_DIR}/{day.isoformat()}.json"] = chosen[day].path
    max_files, max_bytes = MAX_FILES, MAX_FILE_BYTES  # read now, so a test or caller can lower them
    if len(plan) > max_files:
        raise SiteError(f"site would hold {len(plan)} files, over the {max_files} limit")
    for rel, src in plan.items():
        size = src.stat().st_size
        if size > max_bytes:
            raise SiteError(f"{rel} is {size} bytes, over the {max_bytes} byte limit")

    out.mkdir(parents=True, exist_ok=True)
    for rel in sorted(plan):
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(plan[rel], dest)
    return Site(root=out, files=tuple(sorted(plan)),
                editions={day: f.version for day, f in sorted(chosen.items())})


class DryRunUploader:
    """Uploads nothing, reads no secret, calls no network; logs the file list and returns None."""

    def upload(self, site: Site, project: str, branch: str) -> str | None:
        log.info("deploy: dry run for project %s, branch %s; would upload %d files:",
                 project, branch, len(site.files))
        for rel in site.files:
            log.info("deploy:   %s", rel)
        return None


_TAKE_A_PEEK = re.compile(r"Take a peek over at\s+(https://[^\s\x1b]+)")  # \x1b: stop at a colour code
_PAGES_URL = re.compile(r"https://[A-Za-z0-9.-]+\.pages\.dev[^\s\x1b]*")


def parse_deployment_url(stdout: str) -> str | None:
    """The deployment URL wrangler prints (`... Take a peek over at <url>`), else the first
    `https://...pages.dev` address in the output; None if there is none."""
    peek = _TAKE_A_PEEK.search(stdout)
    if peek is not None:
        return peek.group(1)
    any_url = _PAGES_URL.search(stdout)
    return any_url.group(0) if any_url is not None else None


class WranglerUploader:
    """The real upload: `npx --yes wrangler@<WRANGLER_VERSION> pages deploy` (module docstring,
    "Uploading"). `env` defaults to the process environment at upload time; tests never construct
    one that runs."""

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        self._env = env

    def command(self, site: Site, project: str, branch: str) -> list[str]:
        """The argv list: no shell, no secret."""
        return ["npx", "--yes", f"wrangler@{WRANGLER_VERSION}", "pages", "deploy", os.fspath(site.root),
                "--project-name", project, "--branch", branch]

    def upload(self, site: Site, project: str, branch: str) -> str | None:
        source = os.environ if self._env is None else self._env
        if not source.get(TOKEN_ENV) or not source.get(ACCOUNT_ENV):
            raise CredentialsMissing(f"a real upload needs {TOKEN_ENV} and {ACCOUNT_ENV} in the environment")
        env = child_env(source)
        secrets = [env[TOKEN_ENV], env[ACCOUNT_ENV]]
        argv = self.command(site, project, branch)
        tries = 1 + UPLOAD_RETRIES
        last = ""
        for attempt in range(1, tries + 1):
            if attempt > 1:
                time.sleep(RETRY_WAIT_SECONDS)
            try:
                # errors="replace": output that isn't valid UTF-8 is a normal try, never a crash.
                proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                      env=env, timeout=UPLOAD_TIMEOUT_SECONDS, check=False)
            except subprocess.TimeoutExpired as e:
                tail = _last_line(_text(e.stdout), _text(e.stderr), secrets)
                last = f"timed out after {UPLOAD_TIMEOUT_SECONDS} s" + (f": {tail}" if tail else "")
            except OSError as e:
                last = f"could not start npx: {type(e).__name__}"
            else:
                stdout = _text(proc.stdout)
                url = parse_deployment_url(stdout) if proc.returncode == 0 else None
                if url is not None:
                    return url
                tail = _last_line(stdout, _text(proc.stderr), secrets)
                last = (f"exit {proc.returncode}" if proc.returncode else "exit 0 but no deployment URL printed") + \
                    (f": {tail}" if tail else "")
            log.warning("deploy: upload try %d of %d failed: %s", attempt, tries, last)
        raise UploadFailed(f"wrangler pages deploy failed {tries} times; last: {last}")


def child_env(source: Mapping[str, str]) -> dict[str, str]:
    """The environment wrangler runs with: exactly the names in `CHILD_ENV_ALLOWLIST` present in
    `source` (never invented, `source` unchanged), plus `WRANGLER_SEND_METRICS="false"` always, so
    wrangler never posts usage metrics to sparrow.cloudflare.com (a host TDD section 13 doesn't
    list). Nothing else reaches it: not ANTHROPIC_API_KEY (O2), GITHUB_TOKEN or NODE_OPTIONS."""
    env = {k: source[k] for k in CHILD_ENV_ALLOWLIST if k in source}
    env["WRANGLER_SEND_METRICS"] = "false"
    return env


def _text(value: str | bytes | None) -> str:
    """Process output as text; bytes (TimeoutExpired carries bytes) decoded with replacement."""
    if value is None:
        return ""
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else value


def _mask(text: str, secrets: list[str]) -> str:
    """Every secret value replaced by `***`, longest first so no part of one is left showing."""
    for s in sorted((s for s in secrets if s), key=len, reverse=True):
        text = text.replace(s, "***")
    return text


def _last_line(stdout: str, stderr: str, secrets: list[str]) -> str:
    """The last non-blank line of wrangler's output, masked. stdout's lines come first, then
    stderr's, each kept a separate line (never run together), so a non-empty stderr gives its own
    last line: the one that says why."""
    lines = [ln for ln in stdout.splitlines() + stderr.splitlines() if ln.strip()]
    return _mask(lines[-1].strip(), secrets) if lines else ""


def deploy(site: Site, project: str, branch: str, uploader: Uploader) -> DeployResult:
    """Hand `site` to `uploader` and return what it deployed. The production/preview branch rule
    is the CLI's (`main`)."""
    newest = max(site.editions).isoformat() if site.editions else "none"
    log.info("deploy: site %d files, %d editions (newest %s)", len(site.files), len(site.editions), newest)
    url = uploader.upload(site, project, branch)
    if url is None:
        log.info("deploy: dry run, nothing uploaded")
    else:
        log.info("deploy: %s", url)
    return DeployResult(url=url, files=site.files)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m pipeline.deploy",
                                description="Build the site (app + newest edition per date) and deploy it to Pages.")
    p.add_argument("--app-dist", dest="app_dist", required=True, help="the built app (app/dist)")
    p.add_argument("--editions", required=True, help="the data branch's editions/ folder (<date>.v<n>.json)")
    p.add_argument("--out", required=True, help="site folder to write; must not exist or be empty")
    p.add_argument("--project", required=True, help="Cloudflare Pages project name")
    p.add_argument("--branch", required=True, help=f"Pages branch; '{PRODUCTION_BRANCH}' is production")
    p.add_argument("--production", action="store_true", help=f"required with --branch {PRODUCTION_BRANCH}")
    p.add_argument("--dry-run", dest="dry_run", action="store_true", help="build the site, upload nothing")
    p.add_argument("--allow-no-editions", dest="allow_no_editions", action="store_true",
                   help="deploy the app even when the editions folder is empty")
    return p


def main(argv: list[str], uploader: Uploader | None = None) -> int:
    """Run the CLI; returns an exit code (module docstring, "Exit codes"). `uploader` overrides the
    choice of `DryRunUploader` (`--dry-run`) or `WranglerUploader`, for tests."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        args = parser().parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else EXIT_USAGE
    if (args.branch == PRODUCTION_BRANCH) != bool(args.production):
        log.error("deploy: usage: --branch %s needs --production, and --production needs --branch %s",
                  PRODUCTION_BRANCH, PRODUCTION_BRANCH)
        return EXIT_USAGE
    if uploader is None:
        uploader = DryRunUploader() if args.dry_run else WranglerUploader()
    try:
        site = build_site(Path(args.app_dist), Path(args.editions), Path(args.out),
                          allow_no_editions=args.allow_no_editions)
        result = deploy(site, args.project, args.branch, uploader)
    except SiteError as e:
        log.error("deploy: refused, nothing uploaded: %s", e)
        return EXIT_BAD_INPUT
    except CredentialsMissing as e:
        log.error("deploy: %s; nothing uploaded", e)
        return EXIT_NO_CREDENTIALS
    except UploadFailed as e:
        log.error("deploy: upload failed: %s", e)
        return EXIT_UPLOAD_FAILED
    except Exception as e:  # the CLI's catch-all: exit 1
        log.error("deploy: error: %s: %s", type(e).__name__, e)
        return EXIT_ERROR
    if result.url is not None:
        print(result.url, flush=True)  # the last stdout line: the PR's preview link
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
