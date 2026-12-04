"""Where releases come from: GitHub Releases or a plain manifest URL.

:class:`GitHubSource` asks the public API first, without credentials. Only if
that is refused (404/401/403 without a rate limit) and ``auth`` is ``auto`` or
``private`` does it look for the user's own credentials: ``GH_TOKEN`` /
``GITHUB_TOKEN`` in the environment, else ``gh auth token`` (run with a
timeout, the token read from its stdout; no token is ever passed in the
arguments of a process). The token is sent only to the API origin, never to
the storage host GitHub redirects asset downloads to, and never logged.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import urllib.parse
from collections.abc import Generator, Mapping
from pathlib import Path
from typing import IO, Any, Protocol, cast

from ._http import Credential, HttpCache, HttpClient, Response, check_url, origin, rate_limit_until
from .errors import (
    GhMissingError,
    InvalidManifestError,
    NetworkError,
    NoReleaseError,
    NotFoundError,
    RateLimitedError,
    UnauthorizedError,
    UnsafeUrlError,
)
from .manifest import (
    LEGACY_MANIFEST_NAME,
    MANIFEST_NAME,
    MAX_MANIFEST_BYTES,
    Asset,
    Manifest,
    parse_manifest,
)
from .semver import Version, parse_version

log = logging.getLogger("neutralino.updates")

__all__ = ["GitHubSource", "Source", "UrlSource", "find_github_token"]

MAX_API_BYTES = 4 << 20
GITHUB_API = "https://api.github.com"
_TOKEN_RE = re.compile(r"[\x21-\x7e]{1,512}")
_GH_FALLBACKS = (
    "/usr/bin/gh",
    "/usr/local/bin/gh",
    "/opt/homebrew/bin/gh",
    "/home/linuxbrew/.linuxbrew/bin/gh",
)

AssetStream = Generator[tuple[int, dict[str, str], IO[bytes], str]]


class Source(Protocol):
    def fetch_manifest(self, *, prerelease: bool) -> Manifest: ...

    def open_asset(
        self, manifest: Manifest, asset: Asset, *, range_start: int = 0
    ) -> contextlib.AbstractContextManager[tuple[int, dict[str, str], IO[bytes], str]]: ...

    def describe(self) -> str: ...


def _json(resp: Response, what: str) -> Any:
    try:
        return json.loads(resp.body)
    except (ValueError, RecursionError):
        raise NetworkError(f"{what}: response is not JSON") from None


def _url_ok(url: str) -> bool:
    try:
        check_url(url)
    except UnsafeUrlError:
        return False
    return True


def _token_ok(token: str) -> str | None:
    token = token.strip()
    return token if _TOKEN_RE.fullmatch(token) else None


def find_github_token(
    *,
    env: Mapping[str, str] | None = None,
    hostname: str = "github.com",
    timeout: float = 10.0,
    gh_candidates: tuple[str, ...] = _GH_FALLBACKS,
) -> str:
    """The user's GitHub token from ``GH_TOKEN``/``GITHUB_TOKEN`` or ``gh auth token``.

    Raises :class:`GhMissingError` if neither exists, :class:`UnauthorizedError`
    if ``gh`` is not logged in. Never logs the token.
    """
    environ = dict(os.environ if env is None else env)
    for var in ("GH_TOKEN", "GITHUB_TOKEN"):
        value = environ.get(var)
        if value:
            token = _token_ok(value)
            if token:
                log.debug("using GitHub credentials from $%s", var)
                return token
    # An explicit ``env`` is the whole environment: without PATH there is no
    # search path (not os.defpath, which would find the system gh).
    gh = shutil.which("gh", path=environ.get("PATH", ""))
    if gh is None:
        gh = next((c for c in gh_candidates if Path(c).is_file() and os.access(c, os.X_OK)), None)
    if gh is None:
        raise GhMissingError(
            "the repository needs GitHub credentials and none are available",
            hint="install the GitHub CLI and run `gh auth login`, or set GH_TOKEN",
        )
    child_env = {k: v for k, v in environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")}
    child_env["GH_PROMPT_DISABLED"] = "1"
    child_env["NO_COLOR"] = "1"
    try:
        r = subprocess.run(
            [gh, "auth", "token", "--hostname", hostname],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            env=child_env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise NetworkError(f"`gh auth token` did not answer within {timeout:g}s") from None
    except OSError as e:
        raise GhMissingError(f"cannot run gh: {e.strerror or type(e).__name__}") from None
    token = _token_ok(r.stdout.decode("utf-8", "replace")) if r.returncode == 0 else None
    if token is None:
        raise UnauthorizedError(
            "gh is not logged in to GitHub",
            hint="run `gh auth login` with an account that can read the repository",
        )
    log.debug("using GitHub credentials from gh")
    return token


class GitHubSource:
    """Latest release of ``owner/name`` through the GitHub REST API."""

    def __init__(
        self,
        repository: str,
        *,
        application_id: str,
        auth: str = "auto",
        api: str = GITHUB_API,
        http: HttpClient | None = None,
        cache: HttpCache | None = None,
        env: Mapping[str, str] | None = None,
        gh_timeout: float = 10.0,
        gh_candidates: tuple[str, ...] = _GH_FALLBACKS,
    ) -> None:
        self.repository = repository
        self.application_id = application_id
        self.auth = auth
        self.api = check_url(api.rstrip("/"))
        self.http = http or HttpClient()
        self.cache = cache or HttpCache(None)
        self.env = env
        self.gh_timeout = gh_timeout
        self.gh_candidates = gh_candidates
        self._credential: Credential | None = None
        self._assets: dict[str, dict[str, str]] = {}
        self.authenticated = False

    def describe(self) -> str:
        return f"GitHub {self.repository}"

    def __repr__(self) -> str:
        return f"GitHubSource({self.repository!r}, auth={self.auth!r}, api={self.api!r})"

    # ----------------------------------------------------------- credentials
    def _gh_hostname(self) -> str:
        # gh is asked for the API's own host, so the user's github.com token
        # never goes to another API address (a loopback one included).
        host = urllib.parse.urlsplit(self.api).hostname or ""
        return "github.com" if host == "api.github.com" else host

    def _get_credential(self) -> Credential:
        if self._credential is None:
            token = find_github_token(
                env=self.env,
                hostname=self._gh_hostname(),
                timeout=self.gh_timeout,
                gh_candidates=self.gh_candidates,
            )
            self._credential = Credential(token, frozenset({origin(self.api)}))
        return self._credential

    # ------------------------------------------------------------- requests
    def _api_get(self, path: str, cred: Credential | None, *, etag: bool = True) -> Any:
        url = f"{self.api}{path}"
        key = f"{'auth' if cred else 'anon'} {url}"
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        cached = self.cache.lookup(key) if etag else None
        if cached is not None:
            headers["If-None-Match"] = cached[0]
        resp = self.http.get(url, max_bytes=MAX_API_BYTES, headers=headers, credential=cred)
        if resp.status == 304 and cached is not None:
            log.debug("GitHub %s not modified (ETag)", path)
            return json.loads(cached[1])
        self._raise_for(resp, path)
        if etag and resp.headers.get("etag"):
            self.cache.store(key, resp.headers["etag"], resp.body)
        return _json(resp, "GitHub API")

    def _raise_for(self, resp: Response, path: str) -> None:
        if 200 <= resp.status < 300:
            return
        until = rate_limit_until(resp)
        if until is not None:
            self.cache.set_backoff(until)
            raise RateLimitedError("GitHub API rate limit exceeded", retry_at=until)
        if resp.status == 401:
            raise UnauthorizedError(f"GitHub rejected the credentials for {self.repository}")
        if resp.status == 403:
            raise UnauthorizedError(f"GitHub refused access to {self.repository} (HTTP 403)")
        if resp.status == 404:
            raise NotFoundError(f"GitHub: {path} not found")
        raise NetworkError(f"GitHub API answered HTTP {resp.status}")

    def _release(self, cred: Credential | None, prerelease: bool) -> dict[str, Any]:
        try:
            if not prerelease:
                data = self._api_get(f"/repos/{self.repository}/releases/latest", cred)
            else:
                listed = self._api_get(f"/repos/{self.repository}/releases?per_page=30", cred)
                data = self._best(listed)
        except NotFoundError:
            # No release, or no repository (or it is private for this caller)?
            try:
                self._api_get(f"/repos/{self.repository}", cred, etag=False)
            except NotFoundError:
                raise NotFoundError(
                    f"repository {self.repository} not found or not readable"
                    + ("" if cred else " without credentials")
                ) from None
            raise NoReleaseError(f"{self.repository} has no published release") from None
        if not isinstance(data, dict):
            raise NetworkError("GitHub API: unexpected release document")
        return cast("dict[str, Any]", data)

    def _best(self, listed: Any) -> dict[str, Any]:
        best: tuple[Version, dict[str, Any]] | None = None
        for rel in cast("list[Any]", listed) if isinstance(listed, list) else []:
            if not isinstance(rel, dict) or cast("dict[str, Any]", rel).get("draft"):
                continue
            r = cast("dict[str, Any]", rel)
            tag = r.get("tag_name")
            if not isinstance(tag, str):
                continue
            try:
                v = parse_version(tag.removeprefix("v"))
            except ValueError:
                continue
            if best is None or v > best[0]:
                best = (v, r)
        if best is None:
            raise NotFoundError("no release")
        return best[1]

    def _fetch(self, cred: Credential | None, prerelease: bool) -> Manifest:
        release = self._release(cred, prerelease)
        api_origin = origin(self.api)
        assets: dict[str, str] = {}
        for a in cast("list[Any]", release.get("assets") or []):
            if not isinstance(a, dict):
                continue
            name, url = cast("dict[str, Any]", a).get("name"), cast("dict[str, Any]", a).get("url")
            if (
                isinstance(name, str)
                and isinstance(url, str)
                and _url_ok(url)
                and origin(url) == api_origin
            ):
                assets[name] = url
        tag = str(release.get("tag_name") or "?")[:64]
        name = MANIFEST_NAME if MANIFEST_NAME in assets else LEGACY_MANIFEST_NAME
        if name not in assets:
            raise InvalidManifestError(f"release {tag} of {self.repository} has no {MANIFEST_NAME}")
        resp = self.http.get(
            assets[name],
            max_bytes=MAX_MANIFEST_BYTES,
            headers={"Accept": "application/octet-stream"},
            credential=cred,
        )
        self._raise_for(resp, f"release asset {name}")
        manifest = parse_manifest(resp.body, application_id=self.application_id)
        if tag.removeprefix("v") != manifest.version:
            raise InvalidManifestError(
                f"release tag {tag!r} does not match manifest version {manifest.version}"
            )
        self._assets[manifest.version] = assets
        self.authenticated = cred is not None
        return manifest

    # ---------------------------------------------------------------- API
    def fetch_manifest(self, *, prerelease: bool = False) -> Manifest:
        self.cache.check_backoff()
        if self.auth != "private":
            try:
                return self._fetch(None, prerelease)
            except (NotFoundError, UnauthorizedError) as e:
                if self.auth == "public":
                    raise type(e)(
                        str(e), hint='set auth = "auto" or "private" if the repository is private'
                    ) from None
                log.debug(
                    "anonymous GitHub access refused (%s); trying credentials", type(e).__name__
                )
        return self._fetch(self._get_credential(), prerelease)

    @contextlib.contextmanager
    def open_asset(self, manifest: Manifest, asset: Asset, *, range_start: int = 0) -> AssetStream:
        url = self._assets.get(manifest.version, {}).get(asset.name)
        if url is None:
            raise InvalidManifestError(
                f"release {manifest.version} has no asset named {asset.name}"
            )
        headers = {"Accept": "application/octet-stream"}
        if range_start:
            headers["Range"] = f"bytes={range_start}-"
        cred = self._credential if self.authenticated else None
        with self.http.open(url, headers=headers, credential=cred) as r:
            yield r


class UrlSource:
    """A manifest at a fixed URL (self-hosted releases, local test servers)."""

    def __init__(
        self,
        url: str,
        *,
        application_id: str,
        http: HttpClient | None = None,
        cache: HttpCache | None = None,
    ) -> None:
        self.url = check_url(url)
        self.application_id = application_id
        self.http = http or HttpClient()
        self.cache = cache or HttpCache(None)

    def describe(self) -> str:
        return f"manifest {self.url}"

    def __repr__(self) -> str:
        return f"UrlSource({self.url!r})"

    def fetch_manifest(self, *, prerelease: bool = False) -> Manifest:
        headers: dict[str, str] = {"Accept": "application/json"}
        cached = self.cache.lookup(self.url)
        if cached is not None:
            headers["If-None-Match"] = cached[0]
        resp = self.http.get(self.url, max_bytes=MAX_MANIFEST_BYTES, headers=headers)
        if resp.status == 304 and cached is not None:
            body = cached[1]
        elif 200 <= resp.status < 300:
            body = resp.body
            if resp.headers.get("etag"):
                self.cache.store(self.url, resp.headers["etag"], body)
        elif resp.status == 404:
            raise NotFoundError(f"no manifest at {self.url}")
        elif resp.status in (401, 403):
            raise UnauthorizedError(f"access to {self.url} refused (HTTP {resp.status})")
        else:
            raise NetworkError(f"{self.url} answered HTTP {resp.status}")
        return parse_manifest(body, application_id=self.application_id)

    def asset_url(self, asset: Asset) -> str:
        return check_url(urllib.parse.urljoin(self.url, asset.url))

    @contextlib.contextmanager
    def open_asset(self, manifest: Manifest, asset: Asset, *, range_start: int = 0) -> AssetStream:
        headers: dict[str, str] = {}
        if range_start:
            headers["Range"] = f"bytes={range_start}-"
        with self.http.open(self.asset_url(asset), headers=headers) as r:
            yield r
