"""O5: the production GitHub client, `devcost.UrllibGitHub` (contract: pipeline/devcost.py, "The GitHub
API calls" and the `GitHubHTTP` / `UrllibGitHub` docstrings).

The contract says the client is built on `urllib.request`, so these tests replace urllib's HTTP and
HTTPS handlers' `*_open` methods with an in-memory server: every request urllib would send is
recorded (URL, headers, timeout) and answered from a table, and no socket is opened (pytest-socket
also blocks any that would be). Hosts are synthetic; the token is a dummy.

Criteria covered: the zip download follows GitHub's one 302 to artifact storage WITHOUT the
Authorization header, to https only; at most one redirect; non-2xx and oversized bodies fail closed;
the token never appears in an error or on the CLI's output.
"""
from __future__ import annotations

import http.client
import io
import json
import urllib.parse
import urllib.request
import urllib.response
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from pipeline import devcost
from pipeline.devcost import API_VERSION, HTTP_TIMEOUT_S, MAX_ARTIFACT_BYTES, DevCostError, UrllibGitHub

TOKEN = "ghs_dummyTokenForTestsOnly0000000000"
REPO = "example-owner/example-repo"
API = "https://api.github.com"
ZIP_PATH = f"/repos/{REPO}/actions/artifacts/9001/zip"
STORAGE = "https://artifacts.storage.example.test/signed/9001.zip?sig=abc123&se=2026-12-11"


class Response(urllib.response.addinfourl):
    def __init__(self, url: str, code: int, body: bytes, headers: Mapping[str, str]) -> None:
        msg = http.client.HTTPMessage()
        for k, v in headers.items():
            msg[k] = v
        super().__init__(io.BytesIO(body), msg, url, code)
        self.msg = http.client.responses.get(code, "")


@dataclass
class Sent:
    url: str
    headers: dict[str, str]  # lower-cased names, every header urllib would put on the wire
    timeout: object


@dataclass
class Server:
    routes: dict[str, tuple[int, bytes, dict[str, str]]] = field(default_factory=dict)
    sent: list[Sent] = field(default_factory=list)

    def answer(self, req: urllib.request.Request) -> Response:
        url = req.full_url
        self.sent.append(Sent(url, {k.lower(): v for k, v in req.header_items()}, getattr(req, "timeout", None)))
        key = url.split("?", 1)[0] if url.startswith(API) else url
        if key not in self.routes:
            return Response(url, 404, b'{"message": "Not Found"}', {"Content-Type": "application/json"})
        code, body, headers = self.routes[key]
        return Response(url, code, body, headers)

    def to(self, url: str) -> list[Sent]:
        return [s for s in self.sent if s.url.split("?", 1)[0] == url.split("?", 1)[0]]


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Server:
    srv = Server()

    def https_open(self: urllib.request.HTTPSHandler, req: urllib.request.Request) -> Response:
        return srv.answer(req)

    def http_open(self: urllib.request.HTTPHandler, req: urllib.request.Request) -> Response:
        return srv.answer(req)

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", http_open)
    return srv


def json_route(body: object, code: int = 200) -> tuple[int, bytes, dict[str, str]]:
    return (code, json.dumps(body).encode(), {"Content-Type": "application/json"})


def redirect(location: str, code: int = 302) -> tuple[int, bytes, dict[str, str]]:
    return (code, b"", {"Location": location})


def zip_route(body: bytes) -> tuple[int, bytes, dict[str, str]]:
    return (200, body, {"Content-Type": "application/zip", "Content-Length": str(len(body))})


# ---------------------------------------------------------------- construction


def test_client_an_empty_token_is_refused() -> None:
    with pytest.raises(DevCostError):
        UrllibGitHub("")


# ---------------------------------------------------------------- get_json


def test_get_json_sends_the_contract_headers_and_query(server: Server) -> None:
    path = f"/repos/{REPO}/actions/workflows/dev-run.yml/runs"
    server.routes[API + path] = json_route({"total_count": 0, "workflow_runs": []})
    got = UrllibGitHub(TOKEN).get_json(path, {"created": ">=2026-11-30", "per_page": "100", "page": "1"})
    assert dict(got) == {"total_count": 0, "workflow_runs": []}
    [sent] = server.sent
    parts = urllib.parse.urlsplit(sent.url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "api.github.com", path)
    assert urllib.parse.parse_qs(parts.query) == {"created": [">=2026-11-30"], "per_page": ["100"], "page": ["1"]}
    assert sent.headers["authorization"] == f"Bearer {TOKEN}"
    assert sent.headers["accept"] == "application/vnd.github+json"
    assert sent.headers["x-github-api-version"] == API_VERSION == "2022-11-28"
    assert sent.timeout == HTTP_TIMEOUT_S


@pytest.mark.parametrize("code", [401, 403, 404, 500, 502])
def test_get_json_non_2xx_raises_without_the_token(server: Server, code: int) -> None:
    path = f"/repos/{REPO}/actions/runs/1/artifacts"
    server.routes[API + path] = json_route({"message": "nope"}, code=code)
    with pytest.raises(DevCostError) as info:
        UrllibGitHub(TOKEN).get_json(path, {"page": "1"})
    assert TOKEN not in str(info.value)


@pytest.mark.parametrize("body", [b"[1, 2]", b"not json", b'"a string"'], ids=["list", "not-json", "string"])
def test_get_json_a_body_that_is_not_a_json_object_raises(server: Server, body: bytes) -> None:
    path = f"/repos/{REPO}/actions/runs/1/artifacts"
    server.routes[API + path] = (200, body, {"Content-Type": "application/json"})
    with pytest.raises(DevCostError):
        UrllibGitHub(TOKEN).get_json(path, {})


# ---------------------------------------------------------------- criterion: redirect drops Authorization, https only


def test_redirect_storage_request_carries_no_authorization(server: Server) -> None:
    server.routes[API + ZIP_PATH] = redirect(STORAGE)
    server.routes[STORAGE] = zip_route(b"PK-zip-bytes")
    assert UrllibGitHub(TOKEN).get_bytes(ZIP_PATH) == b"PK-zip-bytes"
    api_calls, storage_calls = server.to(API + ZIP_PATH), server.to(STORAGE)
    assert len(api_calls) == 1 and len(storage_calls) == 1
    assert api_calls[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert "authorization" not in storage_calls[0].headers, "the token must never reach the storage host"
    assert all(TOKEN not in v for v in storage_calls[0].headers.values())
    assert storage_calls[0].url == STORAGE, "the signed URL is followed as given"


def test_redirect_a_direct_200_needs_no_redirect(server: Server) -> None:
    server.routes[API + ZIP_PATH] = zip_route(b"PK-direct")
    assert UrllibGitHub(TOKEN).get_bytes(ZIP_PATH) == b"PK-direct"


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_redirect_to_plain_http_is_refused_and_not_requested(server: Server, code: int) -> None:
    plain = "http://artifacts.storage.example.test/signed/9001.zip?sig=abc123"
    server.routes[API + ZIP_PATH] = redirect(plain, code)
    server.routes[plain] = zip_route(b"PK-plain")
    with pytest.raises(DevCostError) as info:
        UrllibGitHub(TOKEN).get_bytes(ZIP_PATH)
    assert server.to(plain) == [], "an http:// location is never fetched"
    assert TOKEN not in str(info.value)


@pytest.mark.parametrize(
    "location", ["ftp://artifacts.storage.example.test/x.zip", "file:///etc/passwd"], ids=["ftp", "file"]
)
def test_redirect_to_another_scheme_is_refused(server: Server, location: str) -> None:
    server.routes[API + ZIP_PATH] = redirect(location)
    with pytest.raises(DevCostError):
        UrllibGitHub(TOKEN).get_bytes(ZIP_PATH)
    assert server.to(location) == []


def test_redirect_a_second_redirect_is_refused(server: Server) -> None:
    hop2 = "https://other.storage.example.test/again.zip"
    server.routes[API + ZIP_PATH] = redirect(STORAGE)
    server.routes[STORAGE] = redirect(hop2)
    server.routes[hop2] = zip_route(b"PK-hop2")
    with pytest.raises(DevCostError):
        UrllibGitHub(TOKEN).get_bytes(ZIP_PATH)
    assert server.to(hop2) == [], "at most one redirect is followed"


@pytest.mark.parametrize("code", [403, 404, 410, 500])
def test_redirect_storage_non_2xx_raises(server: Server, code: int) -> None:
    server.routes[API + ZIP_PATH] = redirect(STORAGE)
    server.routes[STORAGE] = (code, b"<Error/>", {"Content-Type": "application/xml"})
    with pytest.raises(DevCostError):
        UrllibGitHub(TOKEN).get_bytes(ZIP_PATH)


@pytest.mark.parametrize("code", [401, 404, 410, 500])
def test_redirect_api_non_2xx_raises_without_the_token(server: Server, code: int) -> None:
    server.routes[API + ZIP_PATH] = json_route({"message": "Artifact has expired"}, code=code)
    with pytest.raises(DevCostError) as info:
        UrllibGitHub(TOKEN).get_bytes(ZIP_PATH)
    assert TOKEN not in str(info.value)


def test_redirect_a_body_over_the_byte_limit_is_refused(server: Server) -> None:
    server.routes[API + ZIP_PATH] = redirect(STORAGE)
    server.routes[STORAGE] = (200, b"\0" * (MAX_ARTIFACT_BYTES + 1), {"Content-Type": "application/zip"})
    with pytest.raises(DevCostError):
        UrllibGitHub(TOKEN).get_bytes(ZIP_PATH)


# ---------------------------------------------------------------- the CLI never prints the token


def test_cli_never_prints_the_token(server: Server, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = f"/repos/{REPO}/actions/workflows/dev-run.yml/runs"
    server.routes[API + path] = json_route({"message": "Bad credentials"}, code=401)
    code = devcost.main(
        ["fetch", "--now", "2026-12-11T05:00:00+05:30", "--out", str(tmp_path / "dev-costs")],
        environ={"GITHUB_TOKEN": TOKEN, "GITHUB_REPOSITORY": REPO},
    )
    captured = capsys.readouterr()
    assert code == 1
    assert len(server.to(API + path)) == 1, "the real client was used, through urllib"
    assert TOKEN not in captured.out and TOKEN not in captured.err
    assert captured.err.startswith("error: ")
