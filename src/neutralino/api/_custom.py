"""Hand-written parts of the native namespaces.

These reproduce client-side logic of the pinned official client
(``.upstream/client/src/api/*.ts``) that is more than one plain native call.
Generated classes in this package inherit from the mixins defined here.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import functools
import hashlib
import http.client
import ipaddress
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict, TypeVar, Unpack, cast

from ..bundle import ConfigCollector
from ..errors import NativeError, NeutralinoError, UnsupportedError, ValidationError
from ..protocol import check_json, dumps
from ..types import UNSET, JSONValue, StrPath, Unset
from . import _dec, _enc
from ._base import NamespaceBase, SyncNamespaceBase
from .types import (
    ClipboardImage,
    ClipboardImageInput,
    ExecCommandResult,
    NetAuth,
    NetResponse,
    UpdateManifest,
    WindowCreateOptions,
)

__all__ = [
    "AppCustom",
    "ClipboardCustom",
    "ComputerCustom",
    "CustomCustom",
    "DebugCustom",
    "ExtensionsCustom",
    "FilesystemCustom",
    "NetCustom",
    "OsCustom",
    "ResourcesCustom",
    "ServerCustom",
    "StorageCustom",
    "SyncAppCustom",
    "SyncClipboardCustom",
    "SyncComputerCustom",
    "SyncCustomCustom",
    "SyncDebugCustom",
    "SyncExtensionsCustom",
    "SyncFilesystemCustom",
    "SyncNetCustom",
    "SyncOsCustom",
    "SyncResourcesCustom",
    "SyncServerCustom",
    "SyncStorageCustom",
    "SyncUpdaterCustom",
    "SyncWindowCustom",
    "UpdaterCustom",
    "WindowCustom",
    "js_string",
]

A = TypeVar("A", bound=NamespaceBase)


def js_string(value: Any) -> str:
    """``String(value)`` as JavaScript would render it (template literal)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, str):
        return value
    raise ValidationError(f"cannot render {type(value).__name__} as a command-line value")


def _quote_if_space(arg: str) -> str:
    return f'"{arg}"' if " " in arg else arg


# ===================================================================== app
class AppCustom(NamespaceBase):
    async def exit(self, code: int | Unset = UNSET, *, timeout: float | None = None) -> None:
        """Native route ``app.exit``. The runtime never answers; this returns when the
        connection closes (the process ended).

        Warning: on Linux in window mode the pinned runtime crashes instead of
        exiting with ``code`` (ADR-005). Application.shutdown() uses SIGTERM.
        """
        data: dict[str, Any] = {}
        if code is not UNSET:
            data["code"] = _enc.int_(code, "code")
        await self._host.send_no_reply("app.exit", data, timeout=timeout)

    async def kill_process(self, *, timeout: float | None = None) -> None:
        """Native route ``app.killProcess`` (SIGINT on itself). Returns when the
        connection closes."""
        await self._host.send_no_reply("app.killProcess", UNSET, timeout=timeout)

    async def restart_process(
        self,
        *,
        args: str | Unset = UNSET,
        argv: Sequence[str] | None = None,
        timeout: float | None = None,
    ) -> None:
        """Client helper ``app.restartProcess``: start ``NL_ARGS`` (+ ``args``) in the
        background with ``os.execCommand`` then ``app.exit()``.

        ``argv`` defaults to the runtime argv known to an SDK-launched
        Application; extensions must pass it. Prefer Application.restart().

        Caution for SDK-launched runtimes: the relaunched process is not owned
        by the SDK and its ``--path`` is the SDK's private instance directory,
        which is deleted when the Application stops; it can then no longer
        load its resources. Use Application.restart() there.
        """
        argv = list(argv) if argv is not None else self._host.runtime_argv
        if not argv:
            raise UnsupportedError(
                "app.restart_process needs the runtime argv (NL_ARGS); pass argv= or use "
                "Application.restart()"
            )
        command = "".join(" " + _quote_if_space(a) for a in argv)
        if args is not UNSET:
            command += " " + _enc.str_(args, "args")
        await self._host.invoke_native(
            "os.execCommand", {"command": command, "background": True}, timeout=timeout
        )
        # Like the client: exit is requested without waiting for an answer.
        with contextlib.suppress(Exception):
            await self._host.send_no_reply("app.exit", {}, timeout=timeout)


class SyncAppCustom(SyncNamespaceBase[A]):
    def exit(self, code: int | Unset = UNSET, *, timeout: float | None = None) -> None:
        """Blocking form of :meth:`AppApi.exit`."""
        return self._run(cast(AppCustom, self._api).exit(code, timeout=timeout))

    def kill_process(self, *, timeout: float | None = None) -> None:
        """Blocking form of :meth:`AppApi.kill_process`."""
        return self._run(cast(AppCustom, self._api).kill_process(timeout=timeout))

    def restart_process(
        self,
        *,
        args: str | Unset = UNSET,
        argv: Sequence[str] | None = None,
        timeout: float | None = None,
    ) -> None:
        """Blocking form of :meth:`AppApi.restart_process`."""
        return self._run(
            cast(AppCustom, self._api).restart_process(args=args, argv=argv, timeout=timeout)
        )


# ================================================================== window
_SIZE_KEYS = ("width", "height", "minWidth", "minHeight", "maxWidth", "maxHeight", "resizable")


class WindowCustom(NamespaceBase):
    async def set_size(
        self,
        *,
        width: int | Unset = UNSET,
        height: int | Unset = UNSET,
        min_width: int | Unset = UNSET,
        min_height: int | Unset = UNSET,
        max_width: int | Unset = UNSET,
        max_height: int | Unset = UNSET,
        resizable: bool | Unset = UNSET,
        timeout: float | None = None,
    ) -> None:
        """Client helper ``window.setSize``: reads ``window.getSize``, merges the given
        values over it and sends the merged object to ``window.setSize``."""
        given = dict(
            zip(
                _SIZE_KEYS,
                (width, height, min_width, min_height, max_width, max_height, resizable),
                strict=True,
            )
        )
        current = await self._call("window.getSize", UNSET, timeout, window=True)
        merged: dict[str, Any] = (
            dict(cast(dict[str, Any], current)) if isinstance(current, dict) else {}
        )
        for key, value in given.items():
            if value is UNSET:
                continue
            merged[key] = _enc.bool_(value, key) if key == "resizable" else _enc.int_(value, key)
        await self._call("window.setSize", merged, timeout, window=True)

    async def create(
        self,
        url: str,
        options: WindowCreateOptions | Mapping[str, Any] | Unset = UNSET,
        *,
        argv: Sequence[str] | None = None,
        timeout: float | None = None,
    ) -> ExecCommandResult:
        """Client helper ``window.create``: launch another runtime process for ``url``.

        Reproduces the client exactly: from ``NL_ARGS`` keep argv[0] and the
        ``--path=``, ``--debug-mode``, ``--load-dir-res`` arguments, add
        ``--url=`` and ``--window-<kebab-key>=<value>`` for every option
        (``useSavedState`` forced to false), append ``processArgs`` and run it with
        ``os.execCommand({background: true})``. The new window is a separate
        runtime the current connection cannot control (ADR-008); use
        ``app.windows.create`` for a managed window.

        Caution for SDK-launched runtimes: the new process is not owned by the
        SDK (never stopped by it) and shares the parent's private ``--path``,
        which is deleted when the Application stops. Use app.windows.create()
        for windows the SDK manages (ADR-008).
        """
        argv = list(argv) if argv is not None else self._host.runtime_argv
        if not argv:
            raise UnsupportedError(
                "window.create needs the runtime argv (NL_ARGS); pass argv= or use "
                "app.windows.create()"
            )
        opts: dict[str, Any] = {} if options is UNSET else dict(options)
        opts["useSavedState"] = False

        def normalize(arg: Any) -> Any:
            if not isinstance(arg, str):
                return arg
            arg = arg.strip()
            return f'"{arg}"' if " " in arg else arg

        command = ""
        for index, arg in enumerate(argv):
            if "--path=" in arg or "--debug-mode" in arg or "--load-dir-res" in arg or index == 0:
                command += " " + js_string(normalize(arg))
        command += " --url=" + js_string(normalize(_enc.str_(url, "url")))
        for key, value in opts.items():
            if key == "processArgs":
                continue
            cli_key = "-" + re.sub(r"([a-z])([A-Z])", r"\1-\2", key).lower()
            command += f" --window{cli_key}={js_string(normalize(value))}"
        if opts.get("processArgs"):
            command += " " + js_string(opts["processArgs"])
        result = await self._host.invoke_native(
            "os.execCommand", {"command": command, "background": True}, timeout=timeout
        )
        return cast(ExecCommandResult, result)


class SyncWindowCustom(SyncNamespaceBase[A]):
    def set_size(
        self,
        *,
        width: int | Unset = UNSET,
        height: int | Unset = UNSET,
        min_width: int | Unset = UNSET,
        min_height: int | Unset = UNSET,
        max_width: int | Unset = UNSET,
        max_height: int | Unset = UNSET,
        resizable: bool | Unset = UNSET,
        timeout: float | None = None,
    ) -> None:
        """Blocking form of :meth:`WindowApi.set_size`."""
        return self._run(
            cast(WindowCustom, self._api).set_size(
                width=width,
                height=height,
                min_width=min_width,
                min_height=min_height,
                max_width=max_width,
                max_height=max_height,
                resizable=resizable,
                timeout=timeout,
            )
        )

    def create(
        self,
        url: str,
        options: WindowCreateOptions | Mapping[str, Any] | Unset = UNSET,
        *,
        argv: Sequence[str] | None = None,
        timeout: float | None = None,
    ) -> ExecCommandResult:
        """Blocking form of :meth:`WindowApi.create`."""
        return self._run(
            cast(WindowCustom, self._api).create(url, options, argv=argv, timeout=timeout)
        )


# ============================================================== filesystem
class FilesystemCustom(NamespaceBase):
    async def get_joined_path(self, *paths: StrPath, timeout: float | None = None) -> str:
        """Native route ``filesystem.getJoinedPath`` (client takes ``...paths``)."""
        wire = [_enc.path(p, f"paths[{i}]") for i, p in enumerate(paths)]
        return cast(str, await self._call("filesystem.getJoinedPath", {"paths": wire}, timeout))


class SyncFilesystemCustom(SyncNamespaceBase[A]):
    def get_joined_path(self, *paths: StrPath, timeout: float | None = None) -> str:
        """Blocking form of :meth:`FilesystemApi.get_joined_path`."""
        return self._run(cast(FilesystemCustom, self._api).get_joined_path(*paths, timeout=timeout))


# ============================================================== extensions
class ExtensionsCustom(NamespaceBase):
    async def dispatch(
        self,
        extension_id: str,
        event: str,
        data: JSONValue | Unset = UNSET,
        *,
        timeout: float | None = None,
    ) -> None:
        """Client helper ``extensions.dispatch``.

        Like the client: not loaded -> ``NE_EX_EXTNOTL``; connected -> native
        dispatch; loaded but not connected -> wait for ``extClientConnect`` of
        that id (bounded by ``timeout``; the client queues without a limit).
        """
        _enc.str_(extension_id, "extension_id")
        payload: dict[str, Any] = {"extensionId": extension_id, "event": _enc.str_(event, "event")}
        if data is not UNSET:
            payload["data"] = _enc.json_(data, "data")
        effective = self._host.limits.request_timeout if timeout is None else timeout
        connected = asyncio.get_running_loop().create_future()

        def hook(ev: Any) -> None:
            if ev.name == "extClientConnect" and ev.data == extension_id and not connected.done():
                connected.set_result(True)

        remove = self._host.events.add_internal_hook(hook)
        try:
            stats = await self._call("extensions.getStats", UNSET, timeout)
            if extension_id not in stats.get("loaded", []):
                raise NativeError(
                    "NE_EX_EXTNOTL", f"{extension_id} is not loaded", method="extensions.dispatch"
                )
            if extension_id not in stats.get("connected", []):
                try:
                    await asyncio.wait_for(connected, effective)
                except TimeoutError:
                    raise NativeError(
                        "NE_EX_EXTNOTC",
                        f"{extension_id} is not connected yet",
                        method="extensions.dispatch",
                    ) from None
        finally:
            remove()
        await self._call("extensions.dispatch", payload, timeout)


class SyncExtensionsCustom(SyncNamespaceBase[A]):
    def dispatch(
        self,
        extension_id: str,
        event: str,
        data: JSONValue | Unset = UNSET,
        *,
        timeout: float | None = None,
    ) -> None:
        """Blocking form of :meth:`ExtensionsApi.dispatch`."""
        return self._run(
            cast(ExtensionsCustom, self._api).dispatch(extension_id, event, data, timeout=timeout)
        )


# =============================================================== clipboard
_FORMATS: dict[str, tuple[int, list[int]]] = {
    "rgb": (3, [0, 1, 2]),
    "rgba": (4, [0, 1, 2, 3]),
    "argb": (4, [3, 0, 1, 2]),
    "bgra": (4, [2, 1, 0, 3]),
}


def convert_clipboard_image(image: dict[str, Any], fmt: str) -> ClipboardImage:
    """Reproduce the client's readImage pixel conversion byte for byte."""
    raw = _dec.b64(image.get("data"), "clipboard.readImage")
    out = dict(image)
    spec = _FORMATS.get(fmt.lower())
    if spec is None:
        out["data"] = raw
        return cast(ClipboardImage, out)
    channels, pattern = spec
    num_bytes = 4 if image["bpp"] == 32 else 3
    length = image["width"] * image["height"] * channels
    buf = bytearray(length)
    little = sys.byteorder == "little"
    out_index = 0
    for i in range(0, len(raw), num_bytes):
        a = raw[i] if i < len(raw) else 0
        b = raw[i + 1] if i + 1 < len(raw) else 0
        c = raw[i + 2] if i + 2 < len(raw) else 0
        d = (raw[i + 3] if i + 3 < len(raw) else 0) if num_bytes == 4 else 0xFF
        u32 = (
            ((d << 24) | (c << 16) | (b << 8) | a)
            if little
            else ((a << 24) | (b << 16) | (c << 8) | d)
        )
        rgba = [
            (u32 >> image["redShift"]) & 0xFF,
            (u32 >> image["greenShift"]) & 0xFF,
            (u32 >> image["blueShift"]) & 0xFF,
            (u32 >> image["alphaShift"]) & 0xFF,
        ]
        for index, el in enumerate(pattern):
            pos = index + out_index
            if pos < length:  # out-of-range writes are ignored, as in a Uint8Array
                buf[pos] = rgba[el]
        out_index += len(pattern)
    out["data"] = bytes(buf)
    return cast(ClipboardImage, out)


class ClipboardCustom(NamespaceBase):
    async def read_image(
        self, format: str = "", *, timeout: float | None = None
    ) -> ClipboardImage | None:
        """Client helper over ``clipboard.readImage``. ``format`` ('' | rgb | rgba |
        argb | bgra) is applied locally exactly like the client; ``None`` when the
        clipboard holds no image."""
        result = await self._call("clipboard.readImage", UNSET, timeout)
        if not result:
            return None
        return convert_clipboard_image(cast(dict[str, Any], result), _enc.str_(format, "format"))

    async def write_image(
        self, image: ClipboardImageInput | Mapping[str, Any], *, timeout: float | None = None
    ) -> None:
        """Native route ``clipboard.writeImage``; ``data`` bytes are base64-encoded.
        The native side requires alphaMask and alphaShift as well."""
        props = dict(image)
        # Like the client (`e?.data && ...`, where an empty ArrayBuffer is truthy):
        # any bytes value is encoded, including empty pixel data.
        if props.get("data") is not None:
            props["data"] = _enc.b64(props["data"], "image.data")
        check_json(props, max_depth=4, path="image")
        await self._call("clipboard.writeImage", props, timeout)


class SyncClipboardCustom(SyncNamespaceBase[A]):
    def read_image(
        self, format: str = "", *, timeout: float | None = None
    ) -> ClipboardImage | None:
        """Blocking form of :meth:`ClipboardApi.read_image`."""
        return self._run(cast(ClipboardCustom, self._api).read_image(format, timeout=timeout))

    def write_image(
        self, image: ClipboardImageInput | Mapping[str, Any], *, timeout: float | None = None
    ) -> None:
        """Blocking form of :meth:`ClipboardApi.write_image`."""
        return self._run(cast(ClipboardCustom, self._api).write_image(image, timeout=timeout))


# ===================================================================== net
class NetOptions(TypedDict, total=False):
    """Keyword options of :meth:`NetApi.request` and the verb helpers."""

    timeout_ms: int
    params: Mapping[str, str]
    headers: Mapping[str, str]
    auth: NetAuth | Mapping[str, str]
    body: str
    allow_redirects: bool
    encode_path: bool
    keep_alive: bool
    content_type: str
    timeout: float | None


class NetCustom(NamespaceBase):
    async def request(
        self,
        url: str,
        method: str = "GET",
        *,
        timeout_ms: int | Unset = UNSET,
        params: Mapping[str, str] | Unset = UNSET,
        headers: Mapping[str, str] | Unset = UNSET,
        auth: NetAuth | Mapping[str, str] | Unset = UNSET,
        body: str | Unset = UNSET,
        allow_redirects: bool | Unset = UNSET,
        encode_path: bool | Unset = UNSET,
        keep_alive: bool | Unset = UNSET,
        content_type: str | Unset = UNSET,
        timeout: float | None = None,
    ) -> NetResponse:
        """Native route ``net.request`` (client upper-cases ``method``, default GET).

        ``timeout_ms`` is the native request option ``timeout``; ``timeout`` is the
        SDK call deadline in seconds.
        """
        data: dict[str, Any] = {
            "url": _enc.str_(url, "url"),
            "method": (_enc.str_(method or "GET", "method")).upper(),
        }
        opts: dict[str, Any] = {
            "timeout": timeout_ms,
            "params": params,
            "headers": headers,
            "auth": auth,
            "body": body,
            "allowRedirects": allow_redirects,
            "encodePath": encode_path,
            "keepAlive": keep_alive,
            "contentType": content_type,
        }
        for key, value in opts.items():
            if value is not UNSET:
                plain: Any = (
                    dict(cast(Mapping[str, Any], value)) if isinstance(value, Mapping) else value
                )
                data[key] = _enc.json_(plain, key)
        return cast(NetResponse, await self._call("net.request", data, timeout))

    async def _verb(self, verb: str, url: str, kw: Mapping[str, Any]) -> NetResponse:
        if "method" in kw:
            raise ValidationError(
                f"net.{verb.lower()}() fixes the method; use net.request(url, method, ...)"
            )
        return await self.request(url, verb, **cast(NetOptions, kw))

    async def get(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Client helper ``net.get`` = ``request(url, 'GET', options)``."""
        return await self._verb("GET", url, kw)

    async def post(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Client helper ``net.post`` = ``request(url, 'POST', options)``."""
        return await self._verb("POST", url, kw)

    async def put(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Client helper ``net.put`` = ``request(url, 'PUT', options)``."""
        return await self._verb("PUT", url, kw)

    async def patch(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Client helper ``net.patch`` = ``request(url, 'PATCH', options)``."""
        return await self._verb("PATCH", url, kw)

    async def delete(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Client helper ``net.delete`` = ``request(url, 'DELETE', options)``."""
        return await self._verb("DELETE", url, kw)

    async def head(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Client helper ``net.head`` = ``request(url, 'HEAD', options)``."""
        return await self._verb("HEAD", url, kw)

    async def options(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Client helper ``net.options`` = ``request(url, 'OPTIONS', options)``."""
        return await self._verb("OPTIONS", url, kw)


class SyncNetCustom(SyncNamespaceBase[A]):
    def request(self, url: str, method: str = "GET", **kw: Unpack[NetOptions]) -> NetResponse:
        """Blocking form of :meth:`NetApi.request`."""
        return self._run(cast(NetCustom, self._api).request(url, method, **kw))

    def get(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Blocking form of :meth:`NetApi.get`."""
        return self._run(cast(NetCustom, self._api).get(url, **kw))

    def post(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Blocking form of :meth:`NetApi.post`."""
        return self._run(cast(NetCustom, self._api).post(url, **kw))

    def put(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Blocking form of :meth:`NetApi.put`."""
        return self._run(cast(NetCustom, self._api).put(url, **kw))

    def patch(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Blocking form of :meth:`NetApi.patch`."""
        return self._run(cast(NetCustom, self._api).patch(url, **kw))

    def delete(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Blocking form of :meth:`NetApi.delete`."""
        return self._run(cast(NetCustom, self._api).delete(url, **kw))

    def head(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Blocking form of :meth:`NetApi.head`."""
        return self._run(cast(NetCustom, self._api).head(url, **kw))

    def options(self, url: str, **kw: Unpack[NetOptions]) -> NetResponse:
        """Blocking form of :meth:`NetApi.options`."""
        return self._run(cast(NetCustom, self._api).options(url, **kw))


# ================================================================= updater
log = logging.getLogger("neutralino.updater")

MAX_MANIFEST_BYTES = 1024 * 1024
MAX_RESOURCES_BYTES = 512 * 1024 * 1024
# Default total time for install(): download, writes and replace (install(deadline=)).
INSTALL_DEADLINE = 600.0
# Optional manifest field with the hex SHA-256 of the resources file (ADR-009).
MANIFEST_DIGEST_KEY = "resourcesSHA256"
_WRITE_CHUNK = 3 * 1024 * 1024  # upper bound; see _write_chunk
_READ_PIECE = 1024 * 1024  # at most one socket read per worker step
_FRAME_HEADROOM = 4096  # id, method, accessToken, keys and JSON punctuation
_CLEANUP_TIMEOUT = 5.0  # bound for removing a partial download after a failure
_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")
_VERSION_RE = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,9}){0,7}")


def sanitize_app_id(app_id: Any) -> str:
    """settings::getAppId(): drop chars outside [\\w.], collapse dot runs."""
    if not isinstance(app_id, str):
        return "js.neutralino.framework"
    cleaned = re.sub(r"[^\w.]", "", app_id)
    return re.sub(r"[.]{2,}", ".", cleaned)


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _check_url(url: Any, previous: str | None = None) -> None:
    """Transport policy for every updater URL and redirect hop (ADR-009).

    Absolute ``https://`` only. Plain ``http://`` is accepted only for a
    loopback host (127.0.0.0/8, ::1, ``localhost``: local tests and dev
    servers, no network path for an attacker) and never after an https hop.
    Messages never contain the URL (it may carry tokens)."""
    if not isinstance(url, str):
        raise ValueError("update URLs must be strings")
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    host = parts.hostname
    _ = parts.port  # ValueError for a malformed port
    if scheme not in {"http", "https"} or not host:
        raise ValueError("update URLs must be absolute https:// URLs")
    if scheme == "http":
        if not _is_loopback(host):
            raise ValueError("update URLs must use https (plain http only to a loopback host)")
        if previous is not None and urllib.parse.urlsplit(previous).scheme.lower() == "https":
            raise ValueError("update URLs must use https: redirect from https to http refused")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Applies :func:`_check_url` to every redirect hop."""

    max_redirections = 5

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        try:
            _check_url(newurl, req.full_url)
        except ValueError:
            if fp is not None:
                with contextlib.suppress(Exception):
                    fp.close()
            raise
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _Download:
    """One bounded GET whose blocking steps run in worker threads (ADR-009).

    :meth:`open` (connect, TLS, redirects, headers) and :meth:`read` (at most
    one socket read) are single steps, each bounded by the socket timeout, so
    a worker returns within that time even when nobody waits for it any more.
    The body is hashed and counted as it is read; more than ``limit`` bytes is
    an error. :meth:`close` may be called from any thread at any time: if a
    step is in flight, the worker closes the response itself when that step
    returns, and no further step starts. A blocked read is not interrupted."""

    def __init__(self, url: str, limit: int, read_timeout: float) -> None:
        self._url = url
        self._limit = limit
        self._timeout = read_timeout
        self._lock = threading.Lock()
        self._busy = False
        self._closed = False
        self._resp: Any = None
        self.total = 0
        self.digest = hashlib.sha256()

    def _enter(self) -> None:
        with self._lock:
            if self._closed:
                raise ValueError("download closed")
            self._busy = True

    def _leave(self) -> None:
        with self._lock:
            self._busy = False
            closed = self._closed
        if closed:
            self._close_response()

    def _close_response(self) -> None:
        resp, self._resp = self._resp, None
        if resp is not None:
            with contextlib.suppress(Exception):
                resp.close()

    def open(self) -> None:
        _check_url(self._url)
        self._enter()
        try:
            req = urllib.request.Request(  # noqa: S310 (scheme checked above)
                self._url, headers={"User-Agent": "neutralino-python-updater"}
            )
            opener = urllib.request.build_opener(_SafeRedirect)
            try:
                self._resp = opener.open(req, timeout=self._timeout)
            except urllib.error.HTTPError as e:
                e.close()
                raise
        finally:
            self._leave()

    def read(self, size: int = _READ_PIECE) -> bytes:
        """The next piece of the body, ``b""`` at its complete end.

        A body that ends before its Content-Length raises
        ``http.client.IncompleteRead`` (``read1`` does not); a truncated
        chunked body or a malformed response raises ``HTTPException``."""
        self._enter()
        try:
            resp = self._resp
            if resp is None:
                raise ValueError("download not open")
            piece: bytes = resp.read1(size)
            if not piece:
                missing = getattr(resp, "length", None)
                if missing:
                    raise http.client.IncompleteRead(b"", missing)
                return b""
            self.total += len(piece)
            if self.total > self._limit:
                raise ValueError("response too large")
            self.digest.update(piece)
            return piece
        finally:
            self._leave()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            busy = self._busy
        if not busy:
            self._close_response()


def _fetch(url: str, limit: int, timeout: float) -> bytes:
    """GET ``url`` (transport policy of :func:`_check_url`) and return the
    complete body, at most ``limit`` bytes; blocking, used for the manifest.

    Like ``fetch().text()`` in the official client, an incomplete response is
    an error (``http.client.IncompleteRead``/``HTTPException``). Bytes after
    Content-Length are not part of the response (HTTP framing). ``timeout`` is
    the socket timeout and the total time checked between reads."""
    end = time.monotonic() + timeout
    dl = _Download(url, limit, timeout)
    try:
        dl.open()
        parts: list[bytes] = []
        while True:
            if time.monotonic() > end:
                raise TimeoutError("update manifest download exceeded its deadline")
            piece = dl.read()
            if not piece:
                return b"".join(parts)
            parts.append(piece)
    finally:
        dl.close()


def _write_chunk(max_message_bytes: int, partial: str) -> int:
    """Raw bytes per writeBinaryFile/appendBinaryFile frame (ADR-009).

    The base64 text (4 chars per 3 bytes) plus the JSON envelope (id, method,
    access token, the JSON-escaped path) must stay within
    ``Limits.max_message_bytes``; capped at ``_WRITE_CHUNK``."""
    headroom = _FRAME_HEADROOM + len(dumps(partial).encode())
    return max(3, min(_WRITE_CHUNK, (max_message_bytes - headroom) // 4 * 3))


# Everything a failed download or a refused policy raises: socket and TLS
# errors and timeouts (OSError), HTTP status errors (URLError), malformed or
# incomplete responses (HTTPException), and size/scheme/digest/version/JSON
# problems (ValueError).
_FETCH_ERRORS = (OSError, ValueError, urllib.error.URLError, http.client.HTTPException)


# Native routes updater.install needs (ADR-009): chunked write, atomic replace,
# removal of the partial file after a failure or cancellation.
INSTALL_ROUTES = (
    "filesystem.writeBinaryFile",
    "filesystem.appendBinaryFile",
    "filesystem.move",
    "filesystem.remove",
)


def _parse_version(version: Any) -> tuple[int, ...] | None:
    """``N(.N)*`` (1 to 8 numeric components) as a tuple; anything else None."""
    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
        return None
    return tuple(int(p) for p in version.split("."))


def _is_newer(offered: str, running: str | None) -> bool | None:
    """True/False when both versions parse (missing trailing components are
    0, so 1.0 == 1.0.0), None when either does not."""
    a, b = _parse_version(offered), _parse_version(running)
    if a is None or b is None:
        return None
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def _known_config(argv: Sequence[str] | None) -> tuple[str, str | None] | None:
    """The runtime's (NL_APPID, NL_APPVERSION) when the SDK can know them
    without a native call.

    For an SDK-launched runtime in directory mode the config the runtime read is
    the one the SDK staged at ``--path``/neutralino.config.json (no CLI flag
    overrides applicationId or version). In bundle mode the runtime reads the
    config from inside resources.neu, and ``--config-file`` changes the file, so
    those (and external clients without argv) return None and the caller asks
    the runtime.
    """
    if not argv or "--res-mode=directory" not in argv:
        return None
    if any(a.startswith("--config-file") for a in argv):
        return None
    root = next((a.split("=", 1)[1] for a in argv if a.startswith("--path=")), None)
    if root is None:
        return None
    try:
        cfg = json.loads((Path(root) / "neutralino.config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict):
        return None
    c = cast(dict[str, Any], cfg)
    version = c.get("version")
    return sanitize_app_id(c.get("applicationId")), version if isinstance(version, str) else None


def _bundle_target(base: str) -> str:
    """The bundle file to replace: ``base`` itself for a ``*.neu`` path, else
    ``<base>/resources.neu`` (the official client's NL_PATH/resources.neu)."""
    if base.lower().endswith(".neu"):
        return base
    return base.rstrip("/\\") + "/resources.neu"


def _install_error(cause: BaseException) -> NativeError:
    details: dict[str, Any]
    message = "Update installation error"
    if isinstance(cause, NativeError):
        details = {
            "cause_code": cause.code,
            "cause_message": cause.message,
            "cause_method": cause.method,
        }
        message += f": {cause.method} failed with {cause.code}"
        if cause.code == "NE_RT_NATPRME":
            message += (
                f" (updater.install needs {', '.join(INSTALL_ROUTES)} in the "
                "nativeAllowList and write access to the bundle's directory)"
            )
    else:
        details = {"cause": str(cause)}
    return NativeError("NE_UP_UPDINER", message, method="updater.install", details=details)


def _invalid_manifest() -> NativeError:
    return NativeError(
        "NE_UP_CUPDMER",
        "Invalid update manifest or mismatching applicationId",
        method="updater.checkForUpdates",
    )


@dataclass(frozen=True)
class _Manifest:
    """Validated manifest snapshot. Only the typed fields drive install();
    ``text`` (the manifest as received, extra keys included) is only ever
    returned as a fresh copy."""

    text: str
    resources_url: str
    version: str
    sha256: str | None
    running_version: str | None

    def copy(self) -> UpdateManifest:
        return cast(UpdateManifest, json.loads(self.text))


def _validate_manifest(manifest: Any, app_id: str, running: str | None) -> _Manifest:
    if not isinstance(manifest, dict):
        raise _invalid_manifest()
    m = cast(dict[str, Any], manifest)
    aid, version, url = m.get("applicationId"), m.get("version"), m.get("resourcesURL")
    if not (isinstance(aid, str) and aid and aid == app_id):
        raise _invalid_manifest()
    if not (isinstance(version, str) and version and isinstance(url, str) and url):
        raise _invalid_manifest()
    try:
        _check_url(url)
    except ValueError:
        raise _invalid_manifest() from None
    digest: str | None = None
    if MANIFEST_DIGEST_KEY in m:
        d = m[MANIFEST_DIGEST_KEY]
        if not (isinstance(d, str) and _SHA256_RE.fullmatch(d)):
            raise _invalid_manifest()
        digest = d.lower()
    return _Manifest(json.dumps(m), url, version, digest, running)


def _expected_digest(snap: _Manifest, sha256: str | None, allow_unverified: bool) -> str | None:
    explicit: str | None = None
    if sha256 is not None:
        given: Any = sha256  # callers may pass anything at runtime
        if not (isinstance(given, str) and _SHA256_RE.fullmatch(given)):
            raise ValueError("sha256 must be 64 hexadecimal characters")
        explicit = sha256.lower()
    if explicit is not None and snap.sha256 is not None and explicit != snap.sha256:
        raise ValueError(f"the sha256 argument does not match the manifest's {MANIFEST_DIGEST_KEY}")
    digest = explicit or snap.sha256
    if digest is None and not allow_unverified:
        raise ValueError(
            f"no SHA-256 for the update: publish {MANIFEST_DIGEST_KEY} in the manifest or "
            "pass sha256=; allow_unverified=True installs without verification (unsafe)"
        )
    return digest


def _check_version(snap: _Manifest, allow_downgrade: bool) -> None:
    if allow_downgrade:
        return
    newer = _is_newer(snap.version, snap.running_version)
    if newer is None:
        raise ValueError(
            f"cannot compare the update version {snap.version!r} with the running "
            f"version {snap.running_version!r} (numeric N.N.N versions only); "
            "pass allow_downgrade=True to install it anyway"
        )
    if not newer:
        raise ValueError(
            f"the update version {snap.version!r} is not newer than the running "
            f"version {snap.running_version!r}; pass allow_downgrade=True to install it anyway"
        )


# Bundles being replaced by an install in this process (normalised paths).
_INSTALLS: set[str] = set()
_INSTALLS_LOCK = threading.Lock()


def _target_key(target: str) -> str:
    return os.path.normcase(os.path.normpath(target))


async def _in_thread(fn: Callable[[], Any], end: float) -> Any:
    """Run one bounded blocking step in a worker; the total deadline ``end``
    (monotonic) is enforced here, not by the socket timeout. On timeout or
    cancellation the worker is not interrupted: it returns within its socket
    timeout and the caller's ``_Download.close()`` stops it there."""
    remaining = end - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("update download exceeded its deadline")
    fut = asyncio.get_running_loop().run_in_executor(None, fn)
    try:
        return await asyncio.wait_for(fut, remaining)
    except TimeoutError:
        raise TimeoutError("update download exceeded its deadline") from None


def _consume(task: asyncio.Future[Any]) -> None:
    if not task.cancelled():
        task.exception()


class UpdaterCustom(NamespaceBase):
    _snapshot: _Manifest | None = None
    _check_generation: int = 0

    async def check_for_updates(self, url: str, *, timeout: float | None = None) -> UpdateManifest:
        """Client helper ``updater.checkForUpdates`` (ADR-009): fetch the manifest
        and validate ``applicationId`` against the runtime's id (NL_APPID),
        ``version`` and ``resourcesURL`` (non-empty strings) and the optional
        ``resourcesSHA256`` (64 hex digits).

        ``url``, ``resourcesURL`` and every redirect must be https (plain http
        only to a loopback host). Returns a copy of the manifest (extra keys
        kept, never used by install). Starting a check discards the previous
        manifest, so after a failed check install() raises NE_UP_UPDNOUF.

        The id and running version come from the config the SDK staged for its
        own runtime when that is what the runtime read (directory mode);
        otherwise (bundle mode, ``--config-file``, external clients) they are
        read with native ``app.getConfig``, which then must be allowed."""
        if not url:
            raise NativeError(
                "NE_RT_NATRTER", "Missing require parameter: url", method="updater.checkForUpdates"
            )
        self._check_generation += 1
        generation = self._check_generation
        self._snapshot = None
        effective = self._host.limits.request_timeout if timeout is None else timeout
        try:
            _check_url(url)
            raw = await asyncio.wait_for(
                asyncio.to_thread(_fetch, url, MAX_MANIFEST_BYTES, effective), effective
            )
            manifest: Any = json.loads(raw.decode("utf-8"))
            if manifest is None:
                # The client fails reading fields of `null` inside its try: CUPDERR.
                raise ValueError("manifest is null")
        except _FETCH_ERRORS:
            raise NativeError(
                "NE_UP_CUPDERR", "Unable to fetch update manifest", method="updater.checkForUpdates"
            ) from None
        known = _known_config(self._host.runtime_argv)
        if known is None:
            config = await self._host.invoke_native("app.getConfig", timeout=timeout)
            cfg: dict[str, Any] = cast(dict[str, Any], config) if isinstance(config, dict) else {}
            running = cfg.get("version")
            known = (
                sanitize_app_id(cfg.get("applicationId")),
                (running if isinstance(running, str) else None),
            )
        snap = _validate_manifest(manifest, *known)
        if generation == self._check_generation:  # a newer check supersedes this one
            self._snapshot = snap
        return snap.copy()

    async def install(
        self,
        *,
        app_path: StrPath | None = None,
        timeout: float | None = None,
        sha256: str | None = None,
        allow_unverified: bool = False,
        allow_downgrade: bool = False,
        deadline: float | None = None,
    ) -> None:
        """Client helper ``updater.install``: download ``resourcesURL``, verify
        it and replace the application's bundle through native filesystem
        calls (ADR-009).

        Target: ``app_path`` if given (a ``*.neu`` file, or a directory that gets
        ``resources.neu`` like the client's NL_PATH/resources.neu); otherwise the
        bundle an SDK-launched Application was started from (``resources=
        "x.neu"``). An Application started from a resources directory has no
        bundle to replace (its NL_PATH is a private per-instance directory that
        is removed on exit), so that raises UnsupportedError.

        Safety deviations from the official client (all NE_UP_UPDINER, checked
        before any download or write):

        - Integrity: the SHA-256 of the download must equal ``sha256`` (hex) or
          the manifest's ``resourcesSHA256`` (both, if given, must agree). The
          manifest digest is only as trustworthy as the https manifest. With
          neither, install refuses unless ``allow_unverified=True`` (unsafe;
          logs a warning).
        - Version: the manifest ``version`` must be newer than the running
          app's (``N.N.N`` numeric comparison, missing parts are 0); equal,
          older or non-numeric versions need ``allow_downgrade=True``.
        - One install per bundle file at a time in this process; a second one
          fails at once.

        The download is streamed: each piece is hashed and written to a unique
        ``<bundle>.<random>.download`` next to the bundle (writeBinaryFile +
        appendBinaryFile, each frame within ``Limits.max_message_bytes``), and
        ``filesystem.move`` replaces the bundle only when the download is
        complete and verified. ``timeout`` bounds each native call and each
        socket read; ``deadline`` (default ``INSTALL_DEADLINE`` seconds) bounds
        the whole transfer. On failure or cancellation the partial file is
        removed (best effort, bounded) and the old bundle is untouched;
        NE_UP_UPDINER carries the cause in ``details`` and ``__cause__``.
        """
        snap = self._snapshot
        if snap is None:
            raise NativeError(
                "NE_UP_UPDNOUF",
                "No update manifest loaded. Make sure that updater.checkForUpdates() is "
                "called before install().",
                method="updater.install",
            )
        limit: Any = deadline
        if limit is not None and not (
            isinstance(limit, int | float) and not isinstance(limit, bool) and 0 < limit < 1e9
        ):
            raise ValidationError("deadline must be a positive number of seconds")
        base = os.fspath(app_path) if app_path is not None else self._host.app_path
        if not base:
            raise UnsupportedError(
                "updater.install has no resources.neu to replace: the application runs "
                "from a resources directory (or the client was connected without "
                "app_path). Its NL_PATH is the SDK's private per-instance directory, "
                "removed on exit, so writing NL_PATH/resources.neu like the official "
                "client would have no effect. Start the Application with "
                "resources='<bundle>.neu' or pass app_path= (a .neu file or a directory)."
            )
        target = _bundle_target(base)
        try:
            expected = _expected_digest(snap, sha256, allow_unverified)
            _check_version(snap, allow_downgrade)
        except ValueError as e:
            raise _install_error(e) from e
        if expected is None:
            log.warning(
                "updater.install: installing resources without integrity verification "
                "(allow_unverified=True)"
            )
        key = _target_key(target)
        with _INSTALLS_LOCK:
            busy = key in _INSTALLS
            if not busy:
                _INSTALLS.add(key)
        if busy:
            e = RuntimeError("another updater.install is already in progress for this bundle")
            raise _install_error(e) from e
        try:
            await self._transfer(
                snap.resources_url,
                target,
                expected,
                self._host.limits.request_timeout if timeout is None else timeout,
                time.monotonic() + (INSTALL_DEADLINE if deadline is None else deadline),
            )
        finally:
            with _INSTALLS_LOCK:
                _INSTALLS.discard(key)

    async def _transfer(
        self, url: str, target: str, expected: str | None, timeout: float, end: float
    ) -> None:
        partial = f"{target}.{secrets.token_hex(8)}.download"
        step = _write_chunk(self._host.limits.max_message_bytes, partial)
        dl = _Download(url, MAX_RESOURCES_BYTES, timeout)
        written = False  # a write was sent: the partial file may exist
        packed = ConfigCollector("update download")

        def call_timeout() -> float:
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("update download exceeded its deadline")
            return min(timeout, remaining)

        async def write(chunk: bytes | bytearray) -> None:
            nonlocal written
            method = INSTALL_ROUTES[1] if written else INSTALL_ROUTES[0]
            t = call_timeout()
            written = True
            await self._host.invoke_native(
                method, {"path": partial, "data": base64.b64encode(chunk).decode()}, timeout=t
            )

        try:
            await _in_thread(dl.open, end)
            buf = bytearray()
            while piece := await _in_thread(
                functools.partial(dl.read, min(step, _READ_PIECE)), end
            ):
                packed.feed(piece)
                buf += piece
                while len(buf) >= step:
                    await write(buf[:step])
                    del buf[:step]
            dl.close()
            if dl.total == 0:
                raise ValueError("the update download is empty")
            if expected is not None and dl.digest.hexdigest() != expected:
                raise ValueError("the SHA-256 of the update download does not match")
            if buf:
                await write(buf)
            # The runtime will load this bundle's packed config as is (ADR-015):
            # it must be a readable bundle whose config passes the launch checks.
            self._check_new_bundle(packed)
            # Replace the bundle only once the new one is complete and verified.
            await self._host.invoke_native(
                INSTALL_ROUTES[2],
                {"source": partial, "destination": target},
                timeout=call_timeout(),
            )
        except BaseException as e:
            dl.close()
            if written:
                # Something may exist, or a non-native failure (timeout, lost
                # connection, cancellation) leaves it unknown whether a write
                # landed: do not leave a partial bundle behind.
                await self._remove_partial(partial)
            if isinstance(e, (NeutralinoError, *_FETCH_ERRORS)):
                raise _install_error(e) from e
            raise

    def _check_new_bundle(self, packed: ConfigCollector) -> None:
        from ..config import check_bundle_config

        try:
            cfg = packed.config()
            ext = getattr(self._host, "extension_id", None)
            if isinstance(ext, str) and ext:
                check_bundle_config(cfg, ext)
        except ValidationError as e:
            raise ValueError(f"the update download is not a usable resources.neu: {e}") from None

    async def _remove_partial(self, partial: str) -> None:
        """Best effort, bounded by ``_CLEANUP_TIMEOUT``; survives a cancellation
        of the caller (the removal continues; the CancelledError propagates)."""
        task = asyncio.ensure_future(
            self._host.invoke_native(INSTALL_ROUTES[3], {"path": partial}, timeout=_CLEANUP_TIMEOUT)
        )
        task.add_done_callback(_consume)
        try:
            await asyncio.wait_for(asyncio.shield(task), _CLEANUP_TIMEOUT)
        except Exception as e:
            log.warning(
                "updater.install: could not remove the partial download (%s)", type(e).__name__
            )


class SyncUpdaterCustom(SyncNamespaceBase[A]):
    def check_for_updates(self, url: str, *, timeout: float | None = None) -> UpdateManifest:
        """Blocking form of :meth:`UpdaterApi.check_for_updates`."""
        return self._run(cast(UpdaterCustom, self._api).check_for_updates(url, timeout=timeout))

    def install(
        self,
        *,
        app_path: StrPath | None = None,
        timeout: float | None = None,
        sha256: str | None = None,
        allow_unverified: bool = False,
        allow_downgrade: bool = False,
        deadline: float | None = None,
    ) -> None:
        """Blocking form of :meth:`UpdaterApi.install`."""
        return self._run(
            cast(UpdaterCustom, self._api).install(
                app_path=app_path,
                timeout=timeout,
                sha256=sha256,
                allow_unverified=allow_unverified,
                allow_downgrade=allow_downgrade,
                deadline=deadline,
            )
        )


# ======================================== namespaces without hand-written code
class ComputerCustom(NamespaceBase):
    pass


class SyncComputerCustom(SyncNamespaceBase[A]):
    pass


class DebugCustom(NamespaceBase):
    pass


class SyncDebugCustom(SyncNamespaceBase[A]):
    pass


class OsCustom(NamespaceBase):
    pass


class SyncOsCustom(SyncNamespaceBase[A]):
    pass


class StorageCustom(NamespaceBase):
    pass


class SyncStorageCustom(SyncNamespaceBase[A]):
    pass


class ResourcesCustom(NamespaceBase):
    pass


class SyncResourcesCustom(SyncNamespaceBase[A]):
    pass


class ServerCustom(NamespaceBase):
    pass


class SyncServerCustom(SyncNamespaceBase[A]):
    pass


class CustomCustom(NamespaceBase):
    async def call(self, method: str, *args: Any, timeout: float | None = None) -> Any:
        """Invoke a runtime custom method ``custom.<method>`` with the client's
        argument transform: object arguments are merged, others become ``argN``.
        Stock v6.11.0 registers none (see ``get_methods``)."""
        data: dict[str, Any] = {}
        for index, value in enumerate(args):
            if isinstance(value, Mapping):
                data.update(cast(Mapping[str, Any], value))
            else:
                data[f"arg{index}"] = value
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", method):
            raise ValidationError("invalid custom method name")
        return await self._call(f"custom.{method}", _enc.json_(data, "args"), timeout)


class SyncCustomCustom(SyncNamespaceBase[A]):
    def call(self, method: str, *args: Any, timeout: float | None = None) -> Any:
        """Blocking form of :meth:`CustomApi.call`."""
        return self._run(cast(CustomCustom, self._api).call(method, *args, timeout=timeout))
