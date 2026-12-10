"""Deploy the site to Cloudflare Pages: the built app plus the newest version of every edition
(issue O1; TDD section 2 "data branch", section 4 "Pages path and version pinning", section 6 "One
deploy holds everything", section 8, section 9 "Hosting token misused", section 10 "Cloudflare Pages
deploy", section 13 secrets; docs/decisions.md "hosting on Cloudflare Pages via Direct Upload ...
every deploy carries every edition; the default `pages.dev` address").

CONTRACT STUB (agent-loop step 0). Every function below raises NotImplementedError; the docstrings
are the contract the tests are written from.

TDD section 6 names one script, `ops/deploy.sh`. `ops/` is a protected path (docs/gates.md G4), so
the logic lives here and a one-line `ops/deploy.sh` wrapper (`exec python -m pipeline.deploy "$@"`)
is left to the owner's label, or the workflows call this module directly (open question, issue O1).

How it works (this is the contract the tests are written from):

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
  - `--project <name>`: the Pages project name (`<project>.pages.dev`). Not a secret.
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
  `wrangler pages deploy <site> --project-name <project> --branch <branch>` with the two
  environment variables passed through, a `UPLOAD_TIMEOUT_SECONDS` (5 minute) timeout per try and
  `UPLOAD_RETRIES` (2) retries (TDD section 10). It returns the deployment URL wrangler prints.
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
  direct upload", project name as chosen on his card (it fixes the `<project>.pages.dev` address),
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
import logging
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Protocol

log = logging.getLogger("pipeline.deploy")

EDITION_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})\.v([1-9]\d*)\.json$")
SITE_EDITIONS_DIR = "editions"  # served at /editions/<date>.json (TDD section 8)
PRODUCTION_BRANCH = "main"
MAX_FILES = 20_000  # Cloudflare Pages Free, files per deploy (TDD section 14)
MAX_FILE_BYTES = 25 * 1024 * 1024  # Cloudflare Pages Free, 25 MiB a file
UPLOAD_TIMEOUT_SECONDS = 300  # TDD section 10: 5 minutes
UPLOAD_RETRIES = 2  # TDD section 10
TOKEN_ENV = "CLOUDFLARE_API_TOKEN"
ACCOUNT_ENV = "CLOUDFLARE_ACCOUNT_ID"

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
    raise NotImplementedError("O1: parse_edition_name")


def find_editions(editions_dir: Path) -> list[EditionFile]:
    """Every edition file directly in `editions_dir`, sorted by date then version. Other entries
    are ignored (logged). Raises `SiteError` if `editions_dir` is missing, not a folder, or holds a
    symlink."""
    raise NotImplementedError("O1: find_editions")


def newest_per_date(files: Iterable[EditionFile]) -> dict[date, EditionFile]:
    """The highest version of each date, compared as numbers."""
    raise NotImplementedError("O1: newest_per_date")


def check_edition(edition: EditionFile) -> list[str]:
    """Every reason `edition` must not be served, one line each: not JSON, schema errors
    (`pipeline.edition.validate_edition`), or `edition_date` / `edition_version` not matching its
    file name. Empty means it may be served."""
    raise NotImplementedError("O1: check_edition")


def build_site(app_dist: Path, editions_dir: Path, out: Path, *, allow_no_editions: bool = False) -> Site:
    """Write the site tree to `out` (module docstring, "What is uploaded") and return it. Raises
    `SiteError` on any check in the module docstring. No network."""
    raise NotImplementedError("O1: build_site")


class DryRunUploader:
    """Uploads nothing, reads no secret, calls no network; logs the file list and returns None."""

    def upload(self, site: Site, project: str, branch: str) -> str | None:
        raise NotImplementedError("O1: DryRunUploader.upload")


class WranglerUploader:
    """The real upload: `wrangler pages deploy` (module docstring, "Uploading"). `env` defaults to
    the process environment; tests never construct one that runs."""

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        raise NotImplementedError("O1: WranglerUploader")

    def upload(self, site: Site, project: str, branch: str) -> str | None:
        raise NotImplementedError("O1: WranglerUploader.upload")


def deploy(site: Site, project: str, branch: str, uploader: Uploader) -> DeployResult:
    """Hand `site` to `uploader` and return what it deployed. The production/preview branch rule
    is the CLI's (`main`)."""
    raise NotImplementedError("O1: deploy")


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
    raise NotImplementedError("O1: main")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
