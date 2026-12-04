"""Parameter-mapping tests for every wrapper in the inventory (T01, P02).

Generated wrappers are exercised from the inventory itself: for each entry the
test builds sample arguments from the declared types, calls the wrapper on a
recording host and checks the exact wire payload (required-only and
all-options), omission of UNSET options, result decoding and error
propagation. Hand-written client helpers have explicit tests below.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import http.client
import inspect
import json
import re
import socket
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from neutralino.api._custom import convert_clipboard_image, js_string, sanitize_app_id
from neutralino.client import AsyncClient
from neutralino.errors import CallTimeoutError, NativeError, UnsupportedError, ValidationError
from neutralino.events import EventBus
from neutralino.protocol import encode_request
from neutralino.sync_client import Client
from neutralino.types import UNSET, Limits
from tests.support import sdk_bundle_bytes

SDK_BUNDLE = sdk_bundle_bytes()

REPO = Path(__file__).resolve().parents[2]
INV = json.loads((REPO / "contracts" / "api-inventory.json").read_text())
ENTRIES = {e["id"]: e for e in INV["entries"]}


class Recorder:
    """Stands in for AsyncClient: records calls, returns canned results."""

    def __init__(self, results: dict[str, Any] | None = None) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.results = results or {}
        self.limits = Limits()
        self._events = EventBus(None)
        self.runtime_argv: list[str] | None = None
        self.app_path: str | None = None
        self.no_reply: list[tuple[str, Any]] = []
        self.window_waits = 0

    @property
    def events(self) -> EventBus:
        return self._events

    async def invoke_native(self, method: str, data: Any = UNSET, *, timeout: Any = None) -> Any:
        self.calls.append((method, data))
        r = self.results.get(method)
        if isinstance(r, BaseException):
            raise r
        return r

    async def send_no_reply(self, method: str, data: Any = UNSET, *, timeout: Any = None) -> None:
        self.no_reply.append((method, data))

    async def wait_window_ready(self, timeout: Any = None) -> None:
        self.window_waits += 1


def namespace(host: Recorder, ns: str) -> Any:
    from neutralino import client as client_mod

    cls = {name: obj for name, obj in vars(client_mod).items() if name.endswith("Api")}
    mapping = {
        "app": "AppApi",
        "window": "WindowApi",
        "computer": "ComputerApi",
        "debug": "DebugApi",
        "filesystem": "FilesystemApi",
        "os": "OsApi",
        "storage": "StorageApi",
        "extensions": "ExtensionsApi",
        "clipboard": "ClipboardApi",
        "resources": "ResourcesApi",
        "server": "ServerApi",
        "net": "NetApi",
        "custom": "CustomApi",
        "updater": "UpdaterApi",
    }
    return cls[mapping[ns]](host)


def sample(t: str, name: str) -> tuple[Any, Any]:
    """(python value, expected wire value) for an inventory type."""
    if t == "str":
        return f"v-{name}-ž", f"v-{name}-ž"
    if t == "str | None":
        return "x", "x"
    if t == "path":
        return Path(f"/tmp/p {name}"), str(Path(f"/tmp/p {name}"))  # native separators
    if t == "int":
        return 7, 7
    if t == "float":
        return 1.5, 1.5
    if t == "bool":
        return True, True
    if t == "bytes":
        raw = b"\x00\x01\xff bin"
        return raw, base64.b64encode(raw).decode()
    if t == "JSON":
        v = {"k": [1, None, False, 0, ""]}
        return v, v
    if t.startswith("list["):
        v = (
            [{"text": "a"}]
            if "Item" in t
            else (["a", "b"] if "str" in t else [{"name": "n", "extensions": ["x"]}])
        )
        return v, v
    if t.startswith("dict["):
        return {"A": "1"}, {"A": "1"}
    if t in INV["types"]:
        fields = {k.rstrip("?"): v for k, v in INV["types"][t].items()}
        v = {k: sample(ft, k)[0] for k, ft in fields.items() if ft in ("str", "int", "bool")}
        return v, v
    raise AssertionError(f"no sample for {t}")


def sample_result(entry: dict[str, Any]) -> tuple[Any, Any]:
    ret = entry["returns"]
    if ret == "void":
        return None, None
    if entry["decode"] == "base64":
        return base64.b64encode(b"\x00ok\xff").decode(), b"\x00ok\xff"
    if ret == "str":
        return "", ""
    if ret == "int":
        return 0, 0
    if ret == "bool":
        return False, False
    return {"any": [1]}, {"any": [1]}


GENERATED = sorted(
    e["id"]
    for e in INV["entries"]
    if e["status"] == "wrapped" and e["python"]["kind"] == "generated"
)


@pytest.mark.parametrize("eid", GENERATED)
async def test_generated_wrapper_mapping(eid: str) -> None:
    e = ENTRIES[eid]
    host = Recorder()
    raw_result, expect_result = sample_result(e)
    host.results[e["native_route"]] = raw_result
    api = namespace(host, e["namespace"])
    fn = getattr(api, e["python"]["name"])
    required = [a for a in e["args"] if a["required"]]
    optional = [a for a in e["args"] if not a["required"]]
    shape = e["data_shape"]
    spread = shape.split("spread=", 1)[1] if "spread=" in shape else None

    def expected(args: list[dict[str, Any]], with_defaults: bool) -> Any:
        if shape.startswith("array:"):
            return sample(args[0]["type"], args[0]["name"])[1]
        if not e["args"]:
            return UNSET
        wire: dict[str, Any] = {}
        for a in args:
            v = sample(a["type"], a["name"])[1]
            if a["name"] == spread:
                wire.update(v)
            else:
                wire[a["name"]] = v
        if with_defaults:
            for a in optional:
                if a["default"] != "<omit>" and a["name"] not in wire:
                    wire[a["name"]] = a["default"]
        return wire

    # 1) required arguments only: UNSET options are omitted, defaults applied
    pos = [sample(a["type"], a["name"])[0] for a in required]
    result = await fn(*pos)
    assert host.calls[-1] == (e["native_route"], expected(required, True))
    assert result == expect_result
    if e["modes"] == ["window"]:
        assert host.window_waits == 1
    # 2) every option given
    if optional:
        kw = {a["python_name"]: sample(a["type"], a["name"])[0] for a in optional}
        await fn(*pos, **kw)
        assert host.calls[-1] == (e["native_route"], expected(required + optional, False))
    # 3) native errors propagate unchanged
    host.results[e["native_route"]] = NativeError("NE_TEST", "boom", method=e["native_route"])
    with pytest.raises(NativeError) as ei:
        await fn(*pos)
    assert ei.value.code == "NE_TEST"


@pytest.mark.parametrize("eid", GENERATED)
def test_generated_wrapper_signature_matches_inventory(eid: str) -> None:
    e = ENTRIES[eid]
    api = namespace(Recorder(), e["namespace"])
    sig = inspect.signature(getattr(api, e["python"]["name"]))
    params = [p for p in sig.parameters.values() if p.name != "timeout"]
    assert [p.name for p in params] == [a["python_name"] for a in e["args"]]
    for p, a in zip(params, e["args"], strict=True):
        if a["required"]:
            assert p.default is inspect.Parameter.empty
        elif a["positional"]:
            assert p.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        else:
            assert p.kind is inspect.Parameter.KEYWORD_ONLY
    assert "timeout" in sig.parameters


def test_every_wrapped_entry_has_async_and_sync_method() -> None:
    sync_names = {
        "app",
        "window",
        "computer",
        "debug",
        "filesystem",
        "os",
        "storage",
        "extensions",
        "clipboard",
        "resources",
        "server",
        "net",
        "custom",
        "updater",
    }
    missing = []
    for e in INV["entries"]:
        if e["status"] != "wrapped" or e["namespace"] == "events":
            continue
        ns, name = e["python"]["namespace"], e["python"]["name"]
        assert ns in sync_names
        a_cls = AsyncClient.__annotations__[ns]
        s_cls = Client.__annotations__[ns]
        for holder in (a_cls, s_cls):
            mod = (
                sys.modules["neutralino.client"]
                if holder is a_cls
                else sys.modules["neutralino.sync_client"]
            )
            klass = getattr(mod, holder) if isinstance(holder, str) else holder
            if not hasattr(klass, name):
                missing.append(f"{holder}.{name}")
    assert missing == []
    assert hasattr(EventBus, "broadcast") and hasattr(EventBus, "on")


@pytest.mark.parametrize(
    "bad",
    [
        ("filesystem", "read_file", (123,), {}),
        ("filesystem", "write_binary_file", ("/x", "not bytes"), {}),
        ("window", "move", (True, 1), {}),
        ("window", "set_always_on_top", ("yes",), {}),
        ("os", "exec_command", ("ls",), {"envs": {"A": float("nan")}}),
    ],
)
async def test_local_validation_rejects_before_send(bad: tuple[str, str, tuple, dict]) -> None:
    ns, name, args, kw = bad
    host = Recorder()
    with pytest.raises(ValidationError):
        await getattr(namespace(host, ns), name)(*args, **kw)
    assert host.calls == []


# ------------------------------------------------------- hand-written helpers
async def test_app_exit_and_kill_are_no_reply() -> None:
    host = Recorder()
    app = namespace(host, "app")
    await app.exit()
    await app.exit(3)
    await app.kill_process()
    assert host.no_reply == [
        ("app.exit", {}),
        ("app.exit", {"code": 3}),
        ("app.killProcess", UNSET),
    ]


async def test_app_restart_process_reproduces_client_command() -> None:
    host = Recorder()
    host.runtime_argv = ["/opt/my app/neutralino", "--path=/p q", "--load-dir-res"]
    await namespace(host, "app").restart_process(args="--x=1")
    method, data = host.calls[0]
    assert method == "os.execCommand"
    assert data == {
        "command": ' "/opt/my app/neutralino" "--path=/p q" --load-dir-res --x=1',
        "background": True,
    }
    assert host.no_reply == [("app.exit", {})]
    with pytest.raises(UnsupportedError):
        await namespace(Recorder(), "app").restart_process()


async def test_window_set_size_merges_get_size() -> None:
    host = Recorder(
        {
            "window.getSize": {
                "width": 400,
                "height": 300,
                "minWidth": -1,
                "minHeight": -1,
                "maxWidth": -1,
                "maxHeight": -1,
                "resizable": True,
            }
        }
    )
    await namespace(host, "window").set_size(width=800, resizable=False)
    assert host.calls[0] == ("window.getSize", UNSET)
    assert host.calls[1] == (
        "window.setSize",
        {
            "width": 800,
            "height": 300,
            "minWidth": -1,
            "minHeight": -1,
            "maxWidth": -1,
            "maxHeight": -1,
            "resizable": False,
        },
    )
    assert host.window_waits == 2


async def test_window_create_reproduces_client_command() -> None:
    host = Recorder({"os.execCommand": {"pid": 1, "stdOut": "", "stdErr": "", "exitCode": 0}})
    host.runtime_argv = [
        "/a b/neutralino",
        "--path=/root",
        "--debug-mode",
        "--other=1",
        "--load-dir-res",
    ]
    await namespace(host, "window").create(
        "/settings.html",
        {"title": " My Title ", "width": 800, "alwaysOnTop": True, "processArgs": "--foo"},
    )
    method, data = host.calls[0]
    assert method == "os.execCommand" and data["background"] is True
    assert data["command"] == (
        ' "/a b/neutralino" --path=/root --debug-mode --load-dir-res --url=/settings.html'
        ' --window-title="My Title" --window-width=800 --window-always-on-top=true'
        " --window-use-saved-state=false --foo"
    )


def test_js_string() -> None:
    assert [js_string(v) for v in (True, False, None, 3, 2.0, 2.5, "x")] == [
        "true",
        "false",
        "null",
        "3",
        "2",
        "2.5",
        "x",
    ]


async def test_get_joined_path_variadic() -> None:
    host = Recorder({"filesystem.getJoinedPath": "/a/b"})
    assert await namespace(host, "filesystem").get_joined_path("/a", Path("b")) == "/a/b"
    assert host.calls[0] == ("filesystem.getJoinedPath", {"paths": ["/a", "b"]})


async def test_extensions_dispatch_checks_loaded_and_connected() -> None:
    host = Recorder({"extensions.getStats": {"loaded": ["x.y"], "connected": ["x.y"]}})
    await namespace(host, "extensions").dispatch("x.y", "ev", {"a": 1})
    assert host.calls[-1] == (
        "extensions.dispatch",
        {"extensionId": "x.y", "event": "ev", "data": {"a": 1}},
    )
    host2 = Recorder({"extensions.getStats": {"loaded": [], "connected": []}})
    with pytest.raises(NativeError) as ei:
        await namespace(host2, "extensions").dispatch("x.y", "ev")
    assert ei.value.code == "NE_EX_EXTNOTL"


async def test_extensions_dispatch_waits_for_connect() -> None:
    host = Recorder({"extensions.getStats": {"loaded": ["x.y"], "connected": []}})
    ext = namespace(host, "extensions")
    task = asyncio.create_task(ext.dispatch("x.y", "ev", timeout=2))
    await asyncio.sleep(0.05)
    from neutralino.protocol import NativeEvent

    host.events.feed_native(NativeEvent("extClientConnect", "x.y"))
    await task
    assert host.calls[-1][0] == "extensions.dispatch"
    host2 = Recorder({"extensions.getStats": {"loaded": ["x.y"], "connected": []}})
    with pytest.raises(NativeError) as ei:
        await namespace(host2, "extensions").dispatch("x.y", "ev", timeout=0.05)
    assert ei.value.code == "NE_EX_EXTNOTC"


def _image(fmt_pixels: bytes, bpp: int = 32) -> dict[str, Any]:
    return {
        "width": 2,
        "height": 1,
        "bpp": bpp,
        "bpr": 8,
        "redMask": 0xFF0000,
        "greenMask": 0xFF00,
        "blueMask": 0xFF,
        "alphaMask": 0xFF000000,
        "redShift": 16,
        "greenShift": 8,
        "blueShift": 0,
        "alphaShift": 24,
        "data": base64.b64encode(fmt_pixels).decode(),
    }


def test_clipboard_image_conversion_matches_client_algorithm() -> None:
    # two BGRA pixels as stored by X11 (little endian ARGB32)
    raw = bytes([0x10, 0x20, 0x30, 0xFF, 0x01, 0x02, 0x03, 0x80])
    assert convert_clipboard_image(_image(raw), "")["data"] == raw
    rgba = convert_clipboard_image(_image(raw), "rgba")["data"]
    assert rgba == bytes([0x30, 0x20, 0x10, 0xFF, 0x03, 0x02, 0x01, 0x80])
    assert convert_clipboard_image(_image(raw), "RGB")["data"] == bytes(
        [0x30, 0x20, 0x10, 0x03, 0x02, 0x01]
    )
    assert convert_clipboard_image(_image(raw), "argb")["data"] == bytes(
        [0xFF, 0x30, 0x20, 0x10, 0x80, 0x03, 0x02, 0x01]
    )
    assert convert_clipboard_image(_image(raw), "bgra")["data"] == raw


async def test_clipboard_read_and_write_image() -> None:
    host = Recorder({"clipboard.readImage": None})
    assert await namespace(host, "clipboard").read_image() is None
    assert host.calls[0] == ("clipboard.readImage", UNSET)
    img = {**_image(b"\x00" * 8), "data": b"\x00\x01"}
    await namespace(host, "clipboard").write_image(img)
    assert host.calls[-1][1]["data"] == base64.b64encode(b"\x00\x01").decode()
    assert host.calls[-1][1]["alphaShift"] == 24


async def test_net_request_and_verbs() -> None:
    host = Recorder({"net.request": {"status": 200}})
    net = namespace(host, "net")
    await net.request("http://127.0.0.1:1/x", "post", headers={"A": "b"}, timeout_ms=500)
    assert host.calls[-1] == (
        "net.request",
        {"url": "http://127.0.0.1:1/x", "method": "POST", "timeout": 500, "headers": {"A": "b"}},
    )
    for verb in ["get", "post", "put", "patch", "delete", "head", "options"]:
        await getattr(net, verb)("http://h/", body="b")
        assert host.calls[-1] == (
            "net.request",
            {"url": "http://h/", "method": verb.upper(), "body": "b"},
        )


async def test_custom_call_transform() -> None:
    host = Recorder()
    await namespace(host, "custom").call("add", 10, 20, {"addExtraFive": True})
    assert host.calls[-1] == ("custom.add", {"arg0": 10, "arg1": 20, "addExtraFive": True})


def test_sanitize_app_id_matches_runtime() -> None:
    assert sanitize_app_id("org.my-app..x") == "org.myapp.x"
    assert sanitize_app_id(None) == "js.neutralino.framework"


async def test_updater_without_manifest_and_bad_url() -> None:
    up = namespace(Recorder(), "updater")
    with pytest.raises(NativeError) as ei:
        await up.install(app_path="/x")
    assert ei.value.code == "NE_UP_UPDNOUF"
    with pytest.raises(NativeError) as ei2:
        await up.check_for_updates("")
    assert ei2.value.code == "NE_RT_NATRTER"
    with pytest.raises(NativeError) as ei3:
        await up.check_for_updates("file:///etc/passwd")
    assert ei3.value.code == "NE_UP_CUPDERR"


_PARTIAL = r"\.[0-9a-f]{16}\.download"  # unique per install (audit A08)


def _fake_downloads(monkeypatch: pytest.MonkeyPatch, blobs: dict[str, bytes]) -> None:
    """Replace the streaming download with canned bytes (no sockets)."""
    from neutralino.api import _custom

    class FakeDownload:
        def __init__(self, url: str, limit: int, read_timeout: float) -> None:
            self.url = url
            self.total = 0
            self.digest = hashlib.sha256()
            self._data = b""

        def open(self) -> None:
            if self.url not in blobs:
                raise OSError("not found")
            self._data = blobs[self.url]

        def read(self, size: int = 1024) -> bytes:
            piece, self._data = self._data[:size], self._data[size:]
            self.total += len(piece)
            self.digest.update(piece)
            return piece

        def close(self) -> None:
            pass

    monkeypatch.setattr(_custom, "_Download", FakeDownload)


def _updater_host(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    res_mode: str = "directory",
    app_id: str = "org.my-app",
    results: dict[str, Any] | None = None,
) -> Recorder:
    """A Recorder shaped like an SDK-launched client: runtime argv with --path
    pointing at a staged config, loopback fetches replaced by canned bytes."""
    from neutralino.api import _custom

    root = tmp_path / "instance"
    root.mkdir(parents=True)
    (root / "neutralino.config.json").write_text(
        json.dumps({"applicationId": app_id, "version": "1"})
    )
    blobs = {
        "https://h/manifest.json": json.dumps(
            {
                "applicationId": "org.myapp",
                "version": "2",
                "resourcesURL": "https://h/r.neu",
                "resourcesSHA256": hashlib.sha256(SDK_BUNDLE).hexdigest(),
            }
        ).encode(),
        "https://h/r.neu": SDK_BUNDLE,
    }

    def fake_fetch(url: str, limit: int, timeout: float) -> bytes:
        if url not in blobs:
            raise OSError("not found")
        return blobs[url]

    monkeypatch.setattr(_custom, "_fetch", fake_fetch)
    _fake_downloads(monkeypatch, blobs)
    # 4 write frames for the genuine bundle (writeBinaryFile + 3 appends)
    monkeypatch.setattr(_custom, "_WRITE_CHUNK", -(-len(SDK_BUNDLE) // 4))
    host = Recorder(results)
    host.runtime_argv = ["/bin/neutralino", f"--path={root}", f"--res-mode={res_mode}"]
    return host


async def test_updater_check_uses_known_app_id_without_get_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _updater_host(tmp_path, monkeypatch)
    m = await namespace(host, "updater").check_for_updates("https://h/manifest.json")
    assert m["version"] == "2"
    assert "app.getConfig" not in [c[0] for c in host.calls]


async def test_updater_check_falls_back_to_get_config_when_id_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Bundle mode: the runtime reads its config from the bundle, not the staged file.
    host = _updater_host(
        tmp_path,
        monkeypatch,
        res_mode="bundle",
        app_id="org.staged.only",
        results={"app.getConfig": {"applicationId": "org.my-app", "version": "1"}},
    )
    await namespace(host, "updater").check_for_updates("https://h/manifest.json")
    assert [c[0] for c in host.calls] == ["app.getConfig"]
    # An external client (no runtime argv) also asks the runtime.
    host2 = _updater_host(
        tmp_path / "x", monkeypatch, results={"app.getConfig": {"applicationId": "other"}}
    )
    host2.runtime_argv = None
    with pytest.raises(NativeError) as ei:
        await namespace(host2, "updater").check_for_updates("https://h/manifest.json")
    assert ei.value.code == "NE_UP_CUPDMER"
    assert [c[0] for c in host2.calls] == ["app.getConfig"]


async def test_updater_install_default_path_replaces_the_loaded_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _updater_host(tmp_path, monkeypatch)
    host.app_path = "/apps/build/app.neu"  # what AsyncApplication passes for a bundle
    up = namespace(host, "updater")
    await up.check_for_updates("https://h/manifest.json")
    await up.install()
    partial = host.calls[0][1]["path"]
    assert re.fullmatch(r"/apps/build/app\.neu" + _PARTIAL, partial)
    assert [(m, d["path"]) for m, d in host.calls if m != "filesystem.move"] == [
        ("filesystem.writeBinaryFile", partial),
        ("filesystem.appendBinaryFile", partial),
        ("filesystem.appendBinaryFile", partial),
        ("filesystem.appendBinaryFile", partial),
    ]
    written = b"".join(base64.b64decode(d["data"]) for m, d in host.calls if "Binary" in m)
    assert written == SDK_BUNDLE
    assert host.calls[-1] == (
        "filesystem.move",
        {"source": partial, "destination": "/apps/build/app.neu"},
    )
    # An explicit directory keeps the client's <dir>/resources.neu behaviour.
    host.calls.clear()
    await up.install(app_path="/srv/app")
    assert host.calls[-1][1]["destination"] == "/srv/app/resources.neu"


async def test_updater_install_refuses_directory_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _updater_host(tmp_path, monkeypatch)
    host.app_path = None  # AsyncApplication started from a resources directory
    up = namespace(host, "updater")
    await up.check_for_updates("https://h/manifest.json")
    with pytest.raises(UnsupportedError, match="directory"):
        await up.install()
    assert [c[0] for c in host.calls] == []


async def test_updater_install_failure_keeps_native_cause_and_removes_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    denied = NativeError(
        "NE_RT_NATPRME",
        "Missing permission to execute the native method: filesystem.appendBinaryFile",
        method="filesystem.appendBinaryFile",
    )
    host = _updater_host(tmp_path, monkeypatch, results={"filesystem.appendBinaryFile": denied})
    up = namespace(host, "updater")
    await up.check_for_updates("https://h/manifest.json")
    with pytest.raises(NativeError) as ei:
        await up.install(app_path="/srv/app")
    err = ei.value
    assert err.code == "NE_UP_UPDINER"
    assert err.__cause__ is denied
    assert err.details["cause_code"] == "NE_RT_NATPRME"
    assert err.details["cause_method"] == "filesystem.appendBinaryFile"
    assert "filesystem.appendBinaryFile" in err.details["cause_message"]
    assert "nativeAllowList" in err.message and "filesystem.move" in err.message
    assert host.calls[-1][0] == "filesystem.remove"
    assert host.calls[-1][1]["path"] == host.calls[0][1]["path"]
    assert re.fullmatch(r"/srv/app/resources\.neu" + _PARTIAL, host.calls[-1][1]["path"])
    assert "filesystem.move" not in [c[0] for c in host.calls]


async def test_updater_install_download_failure_keeps_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _updater_host(tmp_path, monkeypatch)
    up = namespace(host, "updater")
    await up.check_for_updates("https://h/manifest.json")
    import dataclasses

    assert up._snapshot is not None
    up._snapshot = dataclasses.replace(up._snapshot, resources_url="https://h/missing.neu")
    with pytest.raises(NativeError) as ei:
        await up.install(app_path="/srv/app")
    assert ei.value.code == "NE_UP_UPDINER"
    assert isinstance(ei.value.__cause__, OSError)
    assert ei.value.details["cause"] == "not found"
    assert host.calls == []  # nothing written, nothing to clean up


def test_inventory_python_names_are_snake_case() -> None:
    for e in INV["entries"]:
        n = e["python"]["name"]
        if n:
            assert re.fullmatch(r"[a-z][a-z0-9_]*", n), n


# ------------------------------------------------------- low findings
async def test_net_verbs_are_typed_and_reject_a_method() -> None:
    host = Recorder({"net.request": {"status": 200}})
    net = namespace(host, "net")
    await net.get("http://127.0.0.1:1/x", headers={"a": "b"}, timeout_ms=5)
    assert host.calls[-1] == (
        "net.request",
        {"url": "http://127.0.0.1:1/x", "method": "GET", "headers": {"a": "b"}, "timeout": 5},
    )
    with pytest.raises(ValidationError, match="fixes the method"):
        await net.get("http://127.0.0.1:1/x", method="POST")  # type: ignore[call-arg]


async def test_clipboard_write_image_encodes_empty_pixel_data_like_the_client() -> None:
    host = Recorder()
    clip = namespace(host, "clipboard")
    await clip.write_image({"width": 0, "height": 0, "data": b""})
    assert host.calls[-1][1]["data"] == ""


async def test_events_broadcast_validates_its_arguments() -> None:
    host = Recorder()
    client: Any = type("C", (), {"limits": Limits(), "invoke_native": host.invoke_native})()
    bus = EventBus(client)
    with pytest.raises(ValidationError):
        await bus.broadcast("")
    with pytest.raises(ValidationError):
        await bus.broadcast(123)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        await bus.broadcast("x", {"f": float("nan")})
    await bus.broadcast("x", {"ok": 1})
    assert host.calls[-1] == ("events.broadcast", {"event": "x", "data": {"ok": 1}})


async def test_window_getter_outside_window_mode_raises_instead_of_none() -> None:
    host = Recorder({"window.getTitle": None})
    with pytest.raises(UnsupportedError, match="window mode"):
        await namespace(host, "window").get_title()
    host.results["window.getTitle"] = "T"
    assert await namespace(host, "window").get_title() == "T"


async def test_null_update_manifest_is_a_fetch_error_like_the_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neutralino.api import _custom

    monkeypatch.setattr(_custom, "_fetch", lambda url, limit, timeout: b"null")
    host = Recorder({"app.getConfig": {"applicationId": "org.x", "version": "1"}})
    with pytest.raises(NativeError) as ei:
        await namespace(host, "updater").check_for_updates("http://127.0.0.1:1/m.json")
    assert ei.value.code == "NE_UP_CUPDERR"


# ------------------------------------------- updater download integrity (API-1)
@contextlib.contextmanager
def _raw_http(responses: dict[str, bytes]) -> Iterator[str]:
    """Loopback server answering each path with raw bytes, then closing.

    Lets a test send what http.server cannot: a short body under a larger
    Content-Length, a malformed status line, a truncated chunked body."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    port = srv.getsockname()[1]

    def serve() -> None:
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                head = b""
                while b"\r\n\r\n" not in head:
                    piece = conn.recv(65536)
                    if not piece:
                        break
                    head += piece
                path = head.split(b" ")[1].decode() if b" " in head else "/"
                with contextlib.suppress(OSError):
                    conn.sendall(responses.get(path, b"HTTP/1.1 404 Not Found\r\n\r\n"))

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        with contextlib.suppress(OSError):
            srv.shutdown(socket.SHUT_RDWR)  # unblocks accept() in the server thread
        srv.close()
        thread.join(5)


def _ok(body: bytes) -> bytes:
    return b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s" % (
        len(body),
        body,
    )


def _manifest(base: str, resource: str = "/r.neu", digest: str = "0" * 64) -> bytes:
    return _ok(
        json.dumps(
            {
                "applicationId": "org.x",
                "version": "2",
                "resourcesURL": base + resource,
                "resourcesSHA256": digest,
            }
        ).encode()
    )


_SHORT = b"HTTP/1.1 200 OK\r\nContent-Length: 4096\r\nConnection: close\r\n\r\n" + b"N" * 1000
_BAD_STATUS = b"GARBAGE\r\n\r\n"
_SHORT_CHUNKED = (
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
    b"1000\r\n" + b"N" * 100
)


def _real_updater_host() -> Recorder:
    host = Recorder({"app.getConfig": {"applicationId": "org.x", "version": "1"}})
    host.app_path = "/opt/app/app.neu"
    return host


# A complete, valid manifest under a larger Content-Length: the connection
# dropped before the advertised end, so the response is incomplete.
_SHORT_MANIFEST = (
    b"HTTP/1.1 200 OK\r\nContent-Length: 4096\r\nConnection: close\r\n\r\n"
    + json.dumps(
        {"applicationId": "org.x", "version": "2", "resourcesURL": "http://h/r.neu"}
    ).encode()
)


@pytest.mark.parametrize(
    "bad", [_SHORT_MANIFEST, _BAD_STATUS, _SHORT_CHUNKED], ids=["short", "badstatus", "chunked"]
)
async def test_updater_check_maps_broken_manifest_download_to_cupderr(bad: bytes) -> None:
    with _raw_http({"/m.json": bad}) as base, pytest.raises(NativeError) as ei:
        await namespace(_real_updater_host(), "updater").check_for_updates(
            base + "/m.json", timeout=5
        )
    assert ei.value.code == "NE_UP_CUPDERR"


@pytest.mark.parametrize(
    "bad", [_SHORT, _BAD_STATUS, _SHORT_CHUNKED], ids=["short", "badstatus", "chunked"]
)
async def test_updater_install_never_writes_a_broken_download(bad: bytes) -> None:
    responses: dict[str, bytes] = {"/r.neu": bad}
    with _raw_http(responses) as base:
        responses["/m.json"] = _manifest(base)
        host = _real_updater_host()
        up = namespace(host, "updater")
        await up.check_for_updates(base + "/m.json", timeout=5)
        with pytest.raises(NativeError) as ei:
            await up.install(timeout=5)
    assert ei.value.code == "NE_UP_UPDINER"
    assert isinstance(ei.value.__cause__, http.client.HTTPException)  # not a policy refusal
    assert "cause" in ei.value.details
    methods = [c[0] for c in host.calls]
    assert not [m for m in methods if m.startswith("filesystem.")], methods


async def test_updater_install_writes_a_complete_download() -> None:
    blob = SDK_BUNDLE + bytes(range(256)) * 50
    responses: dict[str, bytes] = {"/r.neu": _ok(blob)}
    with _raw_http(responses) as base:
        responses["/m.json"] = _manifest(base, digest=hashlib.sha256(blob).hexdigest())
        host = _real_updater_host()
        up = namespace(host, "updater")
        await up.check_for_updates(base + "/m.json", timeout=5)
        await up.install(timeout=5)
    written = b"".join(base64.b64decode(d["data"]) for m, d in host.calls if "Binary" in m)
    assert written == blob
    method, move = host.calls[-1]
    assert method == "filesystem.move" and move["destination"] == "/opt/app/app.neu"
    assert re.fullmatch(r"/opt/app/app\.neu" + _PARTIAL, move["source"])


# --------------------------------- updater install chunking and cleanup (API-4)
class LimitedRecorder(Recorder):
    """Recorder that enforces Limits.max_message_bytes like the transport."""

    def __init__(self, limits: Limits, results: dict[str, Any] | None = None) -> None:
        super().__init__(results)
        self.limits = limits
        self.frame_sizes: list[int] = []

    async def invoke_native(self, method: str, data: Any = UNSET, *, timeout: Any = None) -> Any:
        frame = encode_request(
            "0" * 36, method, "t" * 64, data, max_bytes=self.limits.max_message_bytes
        )
        self.frame_sizes.append(len(frame.encode()))
        return await super().invoke_native(method, data, timeout=timeout)


def _patch_fetch(monkeypatch: pytest.MonkeyPatch, blob: bytes) -> None:
    from neutralino.api import _custom

    manifest = json.dumps(
        {
            "applicationId": "org.x",
            "version": "2",
            "resourcesURL": "https://h/r.neu",
            "resourcesSHA256": hashlib.sha256(blob).hexdigest(),
        }
    ).encode()
    monkeypatch.setattr(_custom, "_fetch", lambda url, limit, timeout: manifest)
    _fake_downloads(monkeypatch, {"https://h/r.neu": blob})


async def test_updater_install_chunks_fit_the_configured_message_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blob = SDK_BUNDLE + b"\x00\xffN" * (2 * 1024 * 1024)  # ~6 MiB
    _patch_fetch(monkeypatch, blob)
    limits = Limits(max_message_bytes=2 * 1024 * 1024)
    host = LimitedRecorder(limits, {"app.getConfig": {"applicationId": "org.x", "version": "1"}})
    up = namespace(host, "updater")
    await up.check_for_updates("https://h/m.json")
    await up.install(app_path="/srv/app.neu")
    assert max(host.frame_sizes) <= limits.max_message_bytes
    written = b"".join(base64.b64decode(d["data"]) for m, d in host.calls if "Binary" in m)
    assert written == blob
    assert host.calls[-1][0] == "filesystem.move"


@pytest.mark.parametrize("failing", ["filesystem.writeBinaryFile", "filesystem.appendBinaryFile"])
async def test_updater_install_non_native_failure_removes_partial_and_wraps(
    monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    from neutralino.api import _custom

    _patch_fetch(monkeypatch, SDK_BUNDLE)
    monkeypatch.setattr(_custom, "_WRITE_CHUNK", 9)
    timeout = CallTimeoutError(f"{failing} timed out")
    host = Recorder({"app.getConfig": {"applicationId": "org.x", "version": "1"}, failing: timeout})
    up = namespace(host, "updater")
    await up.check_for_updates("https://h/m.json")
    with pytest.raises(NativeError) as ei:
        await up.install(app_path="/srv/app.neu")
    assert ei.value.code == "NE_UP_UPDINER"
    assert ei.value.__cause__ is timeout
    assert "timed out" in ei.value.details["cause"]
    assert host.calls[-1][0] == "filesystem.remove"
    assert re.fullmatch(r"/srv/app\.neu" + _PARTIAL, host.calls[-1][1]["path"])
    assert "filesystem.move" not in [c[0] for c in host.calls]


async def test_updater_install_message_limit_failure_is_an_install_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A limit too small for any frame: the ValidationError becomes NE_UP_UPDINER.
    _patch_fetch(monkeypatch, SDK_BUNDLE)
    host = LimitedRecorder(
        Limits(max_message_bytes=64), {"app.getConfig": {"applicationId": "org.x", "version": "1"}}
    )
    up = namespace(host, "updater")
    from neutralino.api import _custom

    up._snapshot = _custom._Manifest(
        "{}", "https://h/r.neu", "2", hashlib.sha256(SDK_BUNDLE).hexdigest(), "1"
    )
    with pytest.raises(NativeError) as ei:
        await up.install(app_path="/srv/app.neu")
    assert ei.value.code == "NE_UP_UPDINER"
    assert isinstance(ei.value.__cause__, ValidationError)
    assert "filesystem.move" not in [c[0] for c in host.calls]


# --------------------------------------- platform and security notes (API-3, SECURITY-4)
def _doc(ns: str, name: str) -> str:
    from neutralino import client as client_mod

    cls = {"window": client_mod.WindowApi, "os": client_mod.OsApi}[ns]
    return " ".join((getattr(cls, name).__doc__ or "").split())


def test_set_main_menu_is_documented_as_a_linux_gtk_menu_bar() -> None:
    # window.cpp:1366-1378 packs a GtkMenuShell above the webview on Linux.
    e = ENTRIES["window.setMainMenu"]
    assert "linux" in e["os"]
    for text in (e["notes"], _doc("window", "set_main_menu")):
        assert "No effect on Linux" not in text and "macOS-only" not in text
        assert "GTK menu bar" in text


def test_set_badge_is_recorded_as_a_linux_no_op() -> None:
    # window.cpp:1023-1024: `(void)count;` on Linux/FreeBSD.
    e = ENTRIES["window.setBadge"]
    assert "linux" not in e["os"] and "freebsd" not in e["os"]
    for text in (e["notes"], _doc("window", "set_badge")):
        assert "no-op on Linux" in text


@pytest.mark.parametrize(
    "eid,name", [("os.execCommand", "exec_command"), ("os.spawnProcess", "spawn_process")]
)
def test_command_allow_list_note_states_real_semantics(eid: str, name: str) -> None:
    # Native evidence (audit SECURITY-4): with commandAllowList ["echo"],
    # `echo "$(id -u)"` runs the substitution; only unquoted metacharacters are refused.
    for text in (ENTRIES[eid]["notes"], _doc("os", name)):
        assert "rejects shell metacharacters (probe)" not in text
        assert "first token" in text
        assert "outside quotes" in text
        assert "/bin/sh -c" in text
        assert "untrusted" in text


# ------------------------------- hand-written helpers caught only by sync tests (API-2)
def test_clipboard_24bpp_image_fills_alpha_like_the_client() -> None:
    # 24bpp pixels have no fourth byte; the client uses 0xFF for it (byteD).
    raw = bytes([0x10, 0x20, 0x30, 0x01, 0x02, 0x03])
    img = {**_image(raw, bpp=24), "bpr": 6, "alphaMask": 0}
    assert convert_clipboard_image(img, "rgba")["data"] == bytes(
        [0x30, 0x20, 0x10, 0xFF, 0x03, 0x02, 0x01, 0xFF]
    )
    assert convert_clipboard_image(img, "argb")["data"] == bytes(
        [0xFF, 0x30, 0x20, 0x10, 0xFF, 0x03, 0x02, 0x01]
    )
    assert convert_clipboard_image(img, "rgb")["data"] == bytes(
        [0x30, 0x20, 0x10, 0x03, 0x02, 0x01]
    )
    assert convert_clipboard_image(img, "")["data"] == raw


@pytest.mark.parametrize("version", [None, "", 0])
async def test_update_manifest_without_version_is_rejected(
    monkeypatch: pytest.MonkeyPatch, version: Any
) -> None:
    from neutralino.api import _custom

    manifest: dict[str, Any] = {"applicationId": "org.x", "resourcesURL": "https://h/r.neu"}
    if version is not None:
        manifest["version"] = version
    monkeypatch.setattr(
        _custom, "_fetch", lambda url, limit, timeout: json.dumps(manifest).encode()
    )
    host = Recorder({"app.getConfig": {"applicationId": "org.x", "version": "1"}})
    up = namespace(host, "updater")
    with pytest.raises(NativeError) as ei:
        await up.check_for_updates("https://h/m.json")
    assert ei.value.code == "NE_UP_CUPDMER"
    assert up._snapshot is None
