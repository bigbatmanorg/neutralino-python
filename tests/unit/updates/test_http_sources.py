"""Bounded HTTP, URL policy, GitHub/URL sources and credential handling (P07.04).

Everything runs against loopback servers; a fake ``gh`` script on PATH stands
in for the GitHub CLI. The tests assert that the token reaches only the API
origin: never the storage host GitHub redirects to, never a log record, never
the argv of a spawned process.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from neutralino.updates import (
    GhMissingError,
    GitHubSource,
    InvalidManifestError,
    NetworkError,
    NoReleaseError,
    NotFoundError,
    RateLimitedError,
    UnauthorizedError,
    UnsafeUrlError,
    UrlSource,
    find_github_token,
)
from neutralino.updates._http import (
    Credential,
    HttpCache,
    HttpClient,
    Response,
    check_url,
    rate_limit_until,
)
from tests.support.release_server import FakeServer, publish_github, self_signed_context
from tests.unit.updates.conftest import APP_ID, manifest_doc, publish, release_archive

TOKEN = "ghp_TESTTOKEN0123456789abcdefSECRET"
REPO = "owner/app"


# ---------------------------------------------------------------- policy


@pytest.mark.parametrize(
    "url",
    ["https://api.github.com/x", "http://127.0.0.1:1/x", "http://localhost/x", "http://[::1]:8/x",
     "http://127.8.9.10/x"],
)  # fmt: skip
def test_allowed_urls(url: str) -> None:
    assert check_url(url) == url


@pytest.mark.parametrize(
    "url",
    ["http://example.org/x", "http://10.0.0.1/x", "ftp://example.org/x", "file:///etc/passwd",
     "https://user:pw@example.org/x", "https:///nohost", "https://exa mple.org/", "javascript:x",
     "http://127.0.0.1:99999/x", "//example.org/x"],
)  # fmt: skip
def test_refused_urls(url: str) -> None:
    with pytest.raises(UnsafeUrlError):
        check_url(url)


def test_credential_repr_hides_token() -> None:
    c = Credential(TOKEN, frozenset({"https://api.github.com:443"}))
    assert TOKEN not in repr(c) and TOKEN not in str(c)


# ------------------------------------------------------------------ http


def test_redirects_followed_and_bounded(server: FakeServer) -> None:
    server.add("/final", b"done")
    server.redirect("/a", "/b")
    server.redirect("/b", f"{server.url}/final", 307)
    assert HttpClient().get(f"{server.url}/a", max_bytes=100).body == b"done"
    for i in range(8):
        server.redirect(f"/loop{i}", f"/loop{i + 1}")
    with pytest.raises(NetworkError, match="redirects"):
        HttpClient(max_redirects=3).get(f"{server.url}/loop0", max_bytes=100)


def test_redirect_to_non_loopback_http_refused(server: FakeServer) -> None:
    server.redirect("/a", "http://example.org/evil")
    with pytest.raises(UnsafeUrlError):
        HttpClient().get(f"{server.url}/a", max_bytes=100)


def test_token_only_sent_to_credential_origin() -> None:
    with FakeServer("api") as api, FakeServer("storage") as storage:
        storage.add("/blob", b"data")
        api.redirect("/asset", f"{storage.url}/blob")
        cred = Credential(TOKEN, frozenset({f"http://127.0.0.1:{api.url.rsplit(':', 1)[1]}"}))
        assert HttpClient().get(f"{api.url}/asset", max_bytes=10, credential=cred).body == b"data"
        assert api.requests[0].headers["authorization"] == f"Bearer {TOKEN}"
        assert all("authorization" not in h for h in storage.headers_seen())


def test_response_size_bounded(server: FakeServer) -> None:
    server.add("/big", b"x" * 5000)
    with pytest.raises(NetworkError, match="larger than 1000"):
        HttpClient().get(f"{server.url}/big", max_bytes=1000)


def test_unreachable_is_network_error() -> None:
    with FakeServer() as s:
        url = s.url
    with pytest.raises(NetworkError, match="cannot reach"):
        HttpClient(timeout=2).get(f"{url}/x", max_bytes=10)


def test_rate_limit_detection() -> None:
    now = 1000.0
    r = Response(403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1600"}, b"", "u")
    assert rate_limit_until(r, now) == 1600
    assert rate_limit_until(Response(429, {"retry-after": "30"}, b"", "u"), now) == 1030
    assert rate_limit_until(Response(403, {}, b"", "u"), now) is None
    assert rate_limit_until(Response(404, {"x-ratelimit-remaining": "0"}, b"", "u"), now) is None


def test_http_cache_roundtrip_and_corruption(tmp_path: Path) -> None:
    c = HttpCache(tmp_path / "c" / "http-cache.json")
    assert c.lookup("u") is None and c.backoff_until() == 0
    c.store("u", '"e1"', b'{"a":1}')
    c.set_backoff(123.0)
    assert c.lookup("u") == ('"e1"', b'{"a":1}') and c.backoff_until() == 123.0
    for i in range(40):
        c.store(f"u{i}", "e", b"{}")
    assert len(json.loads(c.path.read_text())["etags"]) == HttpCache.MAX_ENTRIES  # type: ignore[union-attr]
    c.path.write_text("{corrupt")  # type: ignore[union-attr]
    assert c.lookup("u") is None and c.backoff_until() == 0


def test_https_with_self_signed_certificate(tmp_path: Path) -> None:
    ctx = self_signed_context(tmp_path)
    if ctx is None:
        pytest.skip("openssl binary not available to make a test certificate")
    server_ctx, client_ctx = ctx
    with FakeServer("tls", tls=server_ctx) as s:
        s.add("/m", b"secure")
        assert s.url.startswith("https://")
        assert HttpClient(ssl_context=client_ctx).get(f"{s.url}/m", max_bytes=10).body == b"secure"
        with pytest.raises(NetworkError):  # not trusted by the default store
            HttpClient(timeout=5).get(f"{s.url}/m", max_bytes=10)
        # an https -> http downgrade is refused even to loopback
        with FakeServer("plain") as plain:
            plain.add("/m", b"plain")
            s.redirect("/down", f"{plain.url}/m")
            with pytest.raises(UnsafeUrlError, match="https to http"):
                HttpClient(ssl_context=client_ctx).get(f"{s.url}/down", max_bytes=10)


# --------------------------------------------------------------- UrlSource


def test_url_source_fetches_and_resolves_relative_asset(server: FakeServer, tmp_path: Path) -> None:
    url = publish(server, "1.1.0")
    src = UrlSource(url, application_id=APP_ID, cache=HttpCache(tmp_path / "c.json"))
    m = src.fetch_manifest()
    asset = m.asset_for("linux-x86_64")
    assert src.asset_url(asset) == f"{server.url}/rel/{asset.name}"
    with src.open_asset(m, asset) as (status, _h, body, _u):
        assert status == 200 and body.read() == release_archive("1.1.0")


def test_url_source_etag_cache(server: FakeServer, tmp_path: Path) -> None:
    doc = manifest_doc("1.1.0", b"x")
    server.add("/m.json", doc, etag='"v1"')
    src = UrlSource(
        f"{server.url}/m.json", application_id=APP_ID, cache=HttpCache(tmp_path / "c.json")
    )
    assert src.fetch_manifest().version == "1.1.0"
    assert src.fetch_manifest().version == "1.1.0"
    assert server.requests[1].headers.get("if-none-match") == '"v1"'


@pytest.mark.parametrize(("status", "error"), [(404, NotFoundError), (403, UnauthorizedError),
                                               (500, NetworkError)])  # fmt: skip
def test_url_source_errors(server: FakeServer, status: int, error: type[Exception]) -> None:
    server.add("/m.json", b"{}", status=status)
    with pytest.raises(error):
        UrlSource(f"{server.url}/m.json", application_id=APP_ID).fetch_manifest()


def test_url_source_refuses_plain_http_asset(server: FakeServer) -> None:
    server.add("/m.json", manifest_doc("1.1.0", b"x", url="http://example.org/a.tar.gz"))
    src = UrlSource(f"{server.url}/m.json", application_id=APP_ID)
    m = src.fetch_manifest()
    with pytest.raises(UnsafeUrlError):
        src.asset_url(m.asset_for("linux-x86_64"))


# ------------------------------------------------------------ GitHub source


@pytest.fixture
def github() -> Iterator[tuple[FakeServer, FakeServer]]:
    api, storage = FakeServer("api"), FakeServer("storage")
    yield api, storage
    api.close()
    storage.close()


def release_assets(version: str) -> dict[str, bytes]:
    archive = release_archive(version)
    doc = manifest_doc(version, archive)
    return {
        "manifest.json": json.dumps(doc).encode(),
        doc["assets"]["linux-x86_64"]["name"]: archive,
    }


def fake_gh(tmp_path: Path, *, token: str | None = TOKEN, exit_code: int = 0) -> Path:
    """A `gh` that logs its argv and environment keys and prints the token."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    log = tmp_path / "gh-calls.jsonl"
    gh.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"open({str(log)!r}, 'a').write(json.dumps({{'argv': sys.argv[1:], 'env': sorted(os.environ)}}) + '\\n')\n"
        f"print({token!r} if {token is not None!r} else '', end='')\n"
        f"sys.exit({exit_code})\n"
    )
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    return bindir


def source(api: FakeServer, tmp_path: Path, env: dict[str, str], **kw) -> GitHubSource:
    return GitHubSource(REPO, application_id=APP_ID, api=api.url, env=env,
                        cache=HttpCache(tmp_path / "cache.json"), gh_candidates=(), **kw)  # fmt: skip


def no_gh_env(tmp_path: Path) -> dict[str, str]:
    empty = tmp_path / "empty-bin"
    empty.mkdir(exist_ok=True)
    return {"PATH": str(empty)}


def test_public_release_needs_no_credentials(github, tmp_path: Path) -> None:
    api, storage = github
    publish_github(api, storage, REPO, "v1.1.0", release_assets("1.1.0"))
    src = source(api, tmp_path, no_gh_env(tmp_path))
    m = src.fetch_manifest()
    assert m.version == "1.1.0" and not src.authenticated
    asset = m.asset_for("linux-x86_64")
    with src.open_asset(m, asset) as (status, _h, body, final):
        assert status == 200 and body.read() == release_archive("1.1.0")
        assert final.startswith(storage.url)
    assert all("authorization" not in h for h in api.headers_seen() + storage.headers_seen())


@pytest.mark.skipif(sys.platform == "win32", reason="the fake gh is a POSIX shell script")
def test_private_release_with_fake_gh(
    github, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    api, storage = github
    publish_github(api, storage, REPO, "v1.1.0", release_assets("1.1.0"), token=TOKEN)
    env = {"PATH": str(fake_gh(tmp_path)), "HOME": str(tmp_path)}
    src = source(api, tmp_path, env)
    m = src.fetch_manifest()
    assert src.authenticated and m.version == "1.1.0"
    asset = m.asset_for("linux-x86_64")
    with src.open_asset(m, asset) as (status, _h, body, _u):
        assert status == 200 and body.read() == release_archive("1.1.0")
    # anonymous first, then with the token
    assert "authorization" not in api.requests[0].headers
    assert any(h.get("authorization") == f"Bearer {TOKEN}" for h in api.headers_seen())
    # the storage host never sees the token
    assert storage.requests and all("authorization" not in h for h in storage.headers_seen())
    # gh was asked for the token, the token never in any argv
    calls = [json.loads(line) for line in (tmp_path / "gh-calls.jsonl").read_text().splitlines()]
    # gh is asked for the API's own host: a loopback API never gets the
    # user's github.com token (P10 clean-room finding)
    assert calls[0]["argv"] == ["auth", "token", "--hostname", "127.0.0.1"]
    assert all(TOKEN not in " ".join(c["argv"]) for c in calls)
    # never logged, never in reprs
    assert TOKEN not in caplog.text and TOKEN not in repr(src)
    for rec in caplog.records:
        assert TOKEN not in rec.getMessage()
    assert TOKEN not in (tmp_path / "cache.json").read_text()


def test_private_release_with_env_token(github, tmp_path: Path) -> None:
    api, storage = github
    publish_github(api, storage, REPO, "v1.1.0", release_assets("1.1.0"), token=TOKEN)
    env = {**no_gh_env(tmp_path), "GH_TOKEN": TOKEN}
    assert source(api, tmp_path, env).fetch_manifest().version == "1.1.0"
    env = {**no_gh_env(tmp_path), "GITHUB_TOKEN": f"  {TOKEN}\n"}
    assert source(api, tmp_path, env).fetch_manifest().version == "1.1.0"


def test_private_without_gh_is_gh_missing(github, tmp_path: Path) -> None:
    api, storage = github
    publish_github(api, storage, REPO, "v1.1.0", release_assets("1.1.0"), token=TOKEN)
    with pytest.raises(GhMissingError, match="gh auth login"):
        source(api, tmp_path, no_gh_env(tmp_path)).fetch_manifest()


@pytest.mark.skipif(sys.platform == "win32", reason="the fake gh is a POSIX shell script")
def test_gh_not_logged_in_is_unauthorized(github, tmp_path: Path) -> None:
    api, storage = github
    publish_github(api, storage, REPO, "v1.1.0", release_assets("1.1.0"), token=TOKEN)
    env = {"PATH": str(fake_gh(tmp_path, token=None, exit_code=1))}
    with pytest.raises(UnauthorizedError, match="not logged in"):
        source(api, tmp_path, env).fetch_manifest()


def test_wrong_token_is_unauthorized(github, tmp_path: Path) -> None:
    api, storage = github
    publish_github(api, storage, REPO, "v1.1.0", release_assets("1.1.0"), token=TOKEN)
    env = {**no_gh_env(tmp_path), "GH_TOKEN": "ghp_wrong"}
    with pytest.raises(UnauthorizedError, match="rejected"):
        source(api, tmp_path, env).fetch_manifest()


def test_auth_public_does_not_look_for_credentials(github, tmp_path: Path) -> None:
    api, storage = github
    publish_github(api, storage, REPO, "v1.1.0", release_assets("1.1.0"), token=TOKEN)
    env = {"PATH": str(fake_gh(tmp_path)), "GH_TOKEN": TOKEN}
    with pytest.raises(NotFoundError, match='auth = "auto"'):
        source(api, tmp_path, env, auth="public").fetch_manifest()
    assert not (tmp_path / "gh-calls.jsonl").exists()
    assert all("authorization" not in h for h in api.headers_seen())


def test_auth_private_skips_anonymous_request(github, tmp_path: Path) -> None:
    api, storage = github
    publish_github(api, storage, REPO, "v1.1.0", release_assets("1.1.0"), token=TOKEN)
    env = {**no_gh_env(tmp_path), "GH_TOKEN": TOKEN}
    source(api, tmp_path, env, auth="private").fetch_manifest()
    assert all(h.get("authorization") == f"Bearer {TOKEN}" for h in api.headers_seen())


def test_no_release_vs_not_found(github, tmp_path: Path) -> None:
    api, _ = github
    api.add(f"/repos/{REPO}", {"full_name": REPO})
    with pytest.raises(NoReleaseError):
        source(api, tmp_path, no_gh_env(tmp_path), auth="public").fetch_manifest()
    with pytest.raises(NotFoundError, match="not found or not readable"):
        GitHubSource("owner/missing", application_id=APP_ID, api=api.url, auth="public",
                     env=no_gh_env(tmp_path)).fetch_manifest()  # fmt: skip


def test_release_without_manifest_or_wrong_tag(github, tmp_path: Path) -> None:
    api, storage = github
    publish_github(api, storage, REPO, "v1.1.0", {"other.txt": b"x"})
    with pytest.raises(InvalidManifestError, match=r"no manifest\.json"):
        source(api, tmp_path, no_gh_env(tmp_path)).fetch_manifest()
    api.routes.clear()
    publish_github(api, storage, REPO, "v9.9.9", release_assets("1.1.0"))
    with pytest.raises(InvalidManifestError, match="does not match"):
        source(api, tmp_path, no_gh_env(tmp_path)).fetch_manifest()


def test_rate_limit_backs_off_without_network(github, tmp_path: Path) -> None:
    api, _ = github
    reset = int(time.time()) + 600
    api.add(f"/repos/{REPO}/releases/latest", b'{"message":"API rate limit exceeded"}', status=403,
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)})  # fmt: skip
    src = source(api, tmp_path, no_gh_env(tmp_path))
    with pytest.raises(RateLimitedError) as info:
        src.fetch_manifest()
    assert info.value.retry_at == reset
    n = len(api.requests)
    with pytest.raises(RateLimitedError):
        source(api, tmp_path, no_gh_env(tmp_path)).fetch_manifest()  # a new process, same cache
    assert len(api.requests) == n  # no request while backing off
    assert json.loads((tmp_path / "cache.json").read_text())["backoff_until"] == reset


def test_github_etag_reused(github, tmp_path: Path) -> None:
    api, storage = github
    publish_github(api, storage, REPO, "v1.1.0", release_assets("1.1.0"))
    source(api, tmp_path, no_gh_env(tmp_path)).fetch_manifest()
    source(api, tmp_path, no_gh_env(tmp_path)).fetch_manifest()
    latest = [r for r in api.requests if r.path.endswith("/releases/latest")]
    assert latest[1].headers.get("if-none-match") == '"v1.1.0"'


def test_prerelease_channel_picks_highest(github, tmp_path: Path) -> None:
    api, storage = github
    older = {"tag_name": "v1.0.5", "draft": False, "assets": []}
    draft = {"tag_name": "v9.0.0", "draft": True, "assets": []}
    publish_github(api, storage, REPO, "v1.1.0-rc.1", release_assets("1.1.0-rc.1"),
                   prerelease=True, extra_releases=[older, draft])  # fmt: skip
    m = source(api, tmp_path, no_gh_env(tmp_path)).fetch_manifest(prerelease=True)
    assert m.version == "1.1.0-rc.1"


def test_foreign_asset_urls_ignored(github, tmp_path: Path) -> None:
    api, storage = github
    api.add(f"/repos/{REPO}/releases/latest", {"tag_name": "v1.1.0", "assets": [
        {"name": "manifest.json", "url": storage.url + "/evil"}]})  # fmt: skip
    with pytest.raises(InvalidManifestError, match=r"no manifest\.json"):
        source(api, tmp_path, no_gh_env(tmp_path)).fetch_manifest()


@pytest.mark.skipif(sys.platform == "win32", reason="the fake gh is a POSIX shell script")
def test_find_github_token_order(tmp_path: Path) -> None:
    gh_dir = fake_gh(tmp_path, token="from-gh")
    assert find_github_token(env={"GH_TOKEN": "a", "GITHUB_TOKEN": "b", "PATH": str(gh_dir)}) == "a"
    assert find_github_token(env={"GITHUB_TOKEN": "b", "PATH": str(gh_dir)}) == "b"
    assert (
        find_github_token(env={"GH_TOKEN": "bad token with spaces", "PATH": str(gh_dir)})
        == "from-gh"
    )
    call = json.loads((tmp_path / "gh-calls.jsonl").read_text().splitlines()[-1])
    assert "GH_TOKEN" not in call["env"] and "GH_PROMPT_DISABLED" in call["env"]


@pytest.mark.skipif(sys.platform == "win32", reason="the fake gh is a POSIX shell script")
def test_gh_timeout_is_bounded(tmp_path: Path) -> None:
    bindir = tmp_path / "slow"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n")
    gh.chmod(0o755)
    t0 = time.monotonic()
    with pytest.raises(NetworkError, match="did not answer"):
        find_github_token(env={"PATH": str(bindir)}, timeout=0.5, gh_candidates=())
    assert time.monotonic() - t0 < 10
    assert os.environ.get("GH_TOKEN") != "x"  # the test never touches the real environment


def test_explicit_env_without_path_finds_no_gh(tmp_path: Path) -> None:
    """An explicit ``env`` is the whole environment: no PATH means no ``gh``
    from the default search path (P10 clean-room finding)."""
    with pytest.raises(GhMissingError):
        find_github_token(env={}, gh_candidates=())
    with pytest.raises(GhMissingError):
        find_github_token(env={"HOME": str(tmp_path)}, gh_candidates=(str(tmp_path / "no-gh"),))


def test_gh_hostname_is_the_api_host() -> None:
    def host(api: str) -> str:
        return GitHubSource(REPO, application_id=APP_ID, api=api)._gh_hostname()

    assert host("https://api.github.com") == "github.com"
    assert host("http://127.0.0.1:8080") == "127.0.0.1"
    assert host("http://localhost:1") == "localhost"
    assert host("https://ghe.example.test/api/v3") == "ghe.example.test"
