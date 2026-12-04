"""Bounded HTTP for the updater (stdlib ``urllib`` only).

* Only ``https`` URLs; plain ``http`` only for loopback hosts (local tests and
  self-hosted manifests on the same machine). Checked for every hop.
* Redirects are followed by hand (at most ``max_redirects``) so the
  ``Authorization`` header is attached per hop, and only when the hop's
  origin is one of the credential's origins (the API host). It is never sent
  to the host a redirect points to (GitHub asset storage), never on an
  https -> http downgrade, never logged and never part of a URL.
* Timeouts on connect/read, bounded response bodies, an ETag cache and a
  rate-limit backoff persisted in a small JSON file under the app cache dir.
"""

from __future__ import annotations

import contextlib
import email.message
import http.client
import ipaddress
import json
import logging
import os
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Generator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from .errors import NetworkError, RateLimitedError, UnsafeUrlError

log = logging.getLogger("neutralino.updates")

__all__ = ["Credential", "HttpCache", "HttpClient", "Response", "check_url", "is_loopback"]

USER_AGENT = "neutralino-python-updater"
_REDIRECTS = (301, 302, 303, 307, 308)


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def check_url(url: str) -> str:
    """Return ``url`` if it is https, or http to a loopback host; else raise."""
    if not isinstance(url, str) or len(url) > 4096 or any(ord(c) < 33 for c in url):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise UnsafeUrlError("URL must be a printable string without spaces")
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018  (raises on a malformed port)
    except ValueError:
        raise UnsafeUrlError("malformed URL") from None
    if parts.username is not None or parts.password is not None:
        raise UnsafeUrlError("URLs with embedded credentials are refused")
    if not host:
        raise UnsafeUrlError("URL has no host")
    if parts.scheme == "https":
        return url
    if parts.scheme == "http" and is_loopback(host):
        return url
    raise UnsafeUrlError(f"refusing {parts.scheme or 'scheme-less'} URL to {host}: https required")


def origin(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    port = p.port or (443 if p.scheme == "https" else 80)
    return f"{p.scheme}://{(p.hostname or '').lower()}:{port}"


@dataclass(frozen=True)
class Credential:
    """A bearer token and the origins it may be sent to. ``repr`` hides the token."""

    token: str
    origins: frozenset[str]

    def __repr__(self) -> str:
        return f"Credential(origins={sorted(self.origins)!r}, token=<hidden>)"

    __str__ = __repr__


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes
    url: str


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # urllib then raises HTTPError for the 3xx; we follow it ourselves


def _lower_headers(msg: email.message.Message | Mapping[str, str] | None) -> dict[str, str]:
    if msg is None:
        return {}
    return {str(k).lower(): str(v) for k, v in msg.items()}


class HttpClient:
    def __init__(
        self,
        *,
        timeout: float = 15.0,
        max_redirects: int = 5,
        ssl_context: ssl.SSLContext | None = None,
        user_agent: str = USER_AGENT,
    ) -> None:
        self.timeout = timeout
        self.max_redirects = max_redirects
        self.ssl_context = ssl_context
        self.user_agent = user_agent

    def _opener(self, url: str) -> urllib.request.OpenerDirector:
        handlers: list[Any] = [_NoRedirect()]
        if is_loopback(urllib.parse.urlsplit(url).hostname):
            handlers.append(urllib.request.ProxyHandler({}))  # never proxy loopback
        if self.ssl_context is not None:
            handlers.append(urllib.request.HTTPSHandler(context=self.ssl_context))
        return urllib.request.build_opener(*handlers)

    @contextlib.contextmanager
    def open(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        credential: Credential | None = None,
        timeout: float | None = None,
    ) -> Generator[tuple[int, dict[str, str], IO[bytes], str]]:
        """Open ``url`` following redirects; yields (status, headers, body stream, final url).

        Non-2xx statuses are yielded too (the body is the error document)."""
        current = check_url(url)
        prev_scheme = urllib.parse.urlsplit(current).scheme
        for _hop in range(self.max_redirects + 1):
            check_url(current)
            scheme = urllib.parse.urlsplit(current).scheme
            if prev_scheme == "https" and scheme != "https":
                raise UnsafeUrlError("refusing a redirect from https to http")
            prev_scheme = scheme
            req = urllib.request.Request(current, method="GET")  # noqa: S310 - check_url above
            req.add_header("User-Agent", self.user_agent)
            for k, v in (headers or {}).items():
                req.add_header(k, v)
            if credential is not None and origin(current) in credential.origins:
                req.add_unredirected_header("Authorization", f"Bearer {credential.token}")
            try:
                resp: Any = self._opener(current).open(req, timeout=timeout or self.timeout)
            except urllib.error.HTTPError as e:
                if e.code in _REDIRECTS:
                    location = e.headers.get("Location") if e.headers else None
                    e.close()
                    if not location:
                        raise NetworkError(f"HTTP {e.code} redirect without a Location") from None
                    current = urllib.parse.urljoin(current, location)
                    continue
                resp = e
            except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
                reason = getattr(e, "reason", None) or e
                raise NetworkError(
                    f"cannot reach {urllib.parse.urlsplit(current).hostname}: {_safe(reason)}",
                    hint="check the network connection",
                ) from None
            try:
                yield (
                    int(resp.status if hasattr(resp, "status") else resp.code),
                    _lower_headers(resp.headers),
                    resp,
                    current,
                )
            finally:
                resp.close()
            return
        raise NetworkError(f"more than {self.max_redirects} redirects")

    def get(
        self,
        url: str,
        *,
        max_bytes: int,
        headers: Mapping[str, str] | None = None,
        credential: Credential | None = None,
    ) -> Response:
        with self.open(url, headers=headers, credential=credential) as (status, hdrs, body, final):
            try:
                data = body.read(max_bytes + 1)
            except (OSError, ValueError, http.client.HTTPException) as e:
                raise NetworkError(f"reading the response failed: {_safe(e)}") from None
        if len(data) > max_bytes and 200 <= status < 300:
            raise NetworkError(
                f"response from {urllib.parse.urlsplit(final).hostname} "
                f"is larger than {max_bytes} bytes"
            )
        return Response(status, hdrs, data[:max_bytes], final)


def _safe(e: object) -> str:
    text = str(e)
    return text if len(text) <= 200 else text[:200] + "..."


def rate_limit_until(resp: Response, now: float | None = None) -> float | None:
    """Epoch seconds until which requests should pause, or None if not rate-limited."""
    now = time.time() if now is None else now
    h = resp.headers
    limited = (resp.status in (403, 429) and h.get("x-ratelimit-remaining") == "0") or (
        resp.status == 429
    )
    if not limited:
        return None
    if h.get("retry-after", "").isdigit():
        return now + min(int(h["retry-after"]), 24 * 3600)
    if h.get("x-ratelimit-reset", "").isdigit():
        reset = float(h["x-ratelimit-reset"])
        return min(max(reset, now + 1), now + 24 * 3600)
    return now + 15 * 60


class HttpCache:
    """ETag cache and rate-limit backoff in one small private JSON file.

    Only public metadata is stored (URLs without credentials and JSON bodies
    already bounded by the caller); a corrupt file is ignored and rewritten.
    """

    MAX_ENTRIES = 16
    MAX_BODY = 1 << 20

    def __init__(self, path: Path | None) -> None:
        self.path = path

    def _load(self) -> dict[str, Any]:
        if self.path is None:
            return {}
        try:
            with self.path.open("rb") as f:
                raw = f.read(self.MAX_ENTRIES * self.MAX_BODY * 2)
            data = json.loads(raw)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}  # pyright: ignore[reportUnknownVariableType]

    def _save(self, data: dict[str, Any]) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".http-cache.", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                Path(tmp).replace(self.path)
            except BaseException:
                with contextlib.suppress(OSError):
                    Path(tmp).unlink()
                raise
        except OSError as e:
            log.debug("update cache not written: %s", type(e).__name__)

    # ----------------------------------------------------------- backoff
    def backoff_until(self) -> float:
        v = self._load().get("backoff_until", 0)
        return float(v) if isinstance(v, (int, float)) else 0.0

    def check_backoff(self, now: float | None = None) -> None:
        until = self.backoff_until()
        if until > (time.time() if now is None else now):
            raise RateLimitedError(
                "GitHub API rate limit reached; update checks are paused",
                retry_at=until,
                hint=f"try again after {time.strftime('%H:%M:%S', time.localtime(until))}",
            )

    def set_backoff(self, until: float) -> None:
        data = self._load()
        data["backoff_until"] = until
        self._save(data)

    # -------------------------------------------------------------- etag
    def lookup(self, url: str) -> tuple[str, bytes] | None:
        entry = self._load().get("etags", {}).get(url)
        if not isinstance(entry, dict):
            return None
        etag, body = entry.get("etag"), entry.get("body")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if isinstance(etag, str) and isinstance(body, str):
            return etag, body.encode("utf-8")
        return None

    def store(self, url: str, etag: str, body: bytes) -> None:
        if len(body) > self.MAX_BODY:
            return
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            return
        data = self._load()
        etags = data.get("etags")
        if not isinstance(etags, dict):
            etags = {}
        etags.pop(url, None)  # pyright: ignore[reportUnknownMemberType]
        etags[url] = {"etag": etag, "body": text}
        while len(etags) > self.MAX_ENTRIES:  # pyright: ignore[reportUnknownArgumentType]
            etags.pop(next(iter(etags)))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        data["etags"] = etags
        self._save(data)
