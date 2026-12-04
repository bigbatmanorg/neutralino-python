"""P02.06 desktop convenience without a runtime: paths, settings, geometry,
URL/filter validation, routing to the native API and loop-thread refusal."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import NativeError, StartupError, ValidationError
from neutralino.ui import _desktop as d

# ------------------------------------------------------------------ app ids


@pytest.mark.parametrize("good", ["myapp", "org.example.App_1", "a", "x" * 128])
def test_app_id_accepts(good: str) -> None:
    assert d.validate_app_id(good) == good


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "../evil",
        "a/b",
        "a\\b",
        "..",
        ".hidden",
        "a..b",
        "trailing.",
        "with space",
        "x" * 129,
        "CON",
        "nul.app",
        "ünïcode",
        "-dash",
        "C:evil",
    ],
)
def test_app_id_rejects_traversal_and_separators(bad: str) -> None:
    with pytest.raises(ValidationError):
        d.validate_app_id(bad)
    with pytest.raises(ValidationError):
        d.AppPaths(bad, env={"HOME": "/h"})


def test_title_slug() -> None:
    assert d.slug_app_id("My Inventory!") == "my_inventory"
    assert d.slug_app_id("Café ✓ 2") == "cafe_2"
    assert d.slug_app_id("✓✓") is None


# -------------------------------------------------------------------- paths


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="computes Linux paths, which the Windows host builds with its own separators",
)
def test_paths_linux_xdg_env() -> None:
    env = {
        "HOME": "/home/u",
        "XDG_DATA_HOME": "/x/data",
        "XDG_CONFIG_HOME": "/x/config",
        "XDG_CACHE_HOME": "/x/cache",
        "XDG_STATE_HOME": "/x/state",
    }
    p = d.AppPaths("myapp", platform="linux", env=env)
    assert {k: str(v) for k, v in p.locations().items()} == {
        "data": "/x/data/myapp",
        "config": "/x/config/myapp",
        "cache": "/x/cache/myapp",
        "state": "/x/state/myapp",
        "log": "/x/state/myapp/log",
    }


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="computes Linux paths, which the Windows host builds with its own separators",
)
def test_paths_linux_defaults_and_relative_xdg_ignored() -> None:
    env = {"HOME": "/home/u", "XDG_CONFIG_HOME": "relative/cfg", "XDG_DATA_HOME": ""}
    p = d.AppPaths("myapp", platform="linux", env=env)
    assert str(p.location("data")) == "/home/u/.local/share/myapp"
    assert str(p.location("config")) == "/home/u/.config/myapp"
    assert str(p.location("cache")) == "/home/u/.cache/myapp"
    assert str(p.location("state")) == "/home/u/.local/state/myapp"
    assert str(p.location("log")) == "/home/u/.local/state/myapp/log"
    # FreeBSD and other POSIX systems use the XDG layout too.
    assert d.AppPaths("myapp", platform="freebsd14", env=env).location("config") == p.location(
        "config"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="computes macOS paths, which the Windows host builds with its own separators",
)
def test_paths_macos() -> None:
    p = d.AppPaths("myapp", platform="darwin", env={"HOME": "/Users/u", "XDG_DATA_HOME": "/x"})
    assert {k: str(v) for k, v in p.locations().items()} == {
        "data": "/Users/u/Library/Application Support/myapp/data",
        "config": "/Users/u/Library/Application Support/myapp/config",
        "state": "/Users/u/Library/Application Support/myapp/state",
        "cache": "/Users/u/Library/Caches/myapp",
        "log": "/Users/u/Library/Logs/myapp",
    }


def test_paths_windows() -> None:
    env = {
        "APPDATA": r"C:\Users\u\AppData\Roaming",
        "LOCALAPPDATA": r"D:\Local",
        "USERPROFILE": r"C:\Users\u",
    }
    p = d.AppPaths("myapp", platform="win32", env=env)
    assert {k: str(v) for k, v in p.locations().items()} == {
        "data": r"C:\Users\u\AppData\Roaming\myapp\data",
        "config": r"C:\Users\u\AppData\Roaming\myapp\config",
        "cache": r"D:\Local\myapp\cache",
        "state": r"D:\Local\myapp\state",
        "log": r"D:\Local\myapp\log",
    }
    fallback = d.AppPaths("myapp", platform="win32", env={"USERPROFILE": r"C:\Users\v"})
    assert str(fallback.location("config")) == r"C:\Users\v\AppData\Roaming\myapp\config"
    assert str(fallback.location("cache")) == r"C:\Users\v\AppData\Local\myapp\cache"


def test_paths_unknown_kind() -> None:
    with pytest.raises(ValidationError):
        d.AppPaths("a", env={"HOME": "/h"}).location("tmp")  # type: ignore[arg-type]


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes")
def test_paths_created_lazily_private(tmp_path: Path) -> None:
    env = {"HOME": str(tmp_path / "home")}
    p = d.AppPaths("myapp", platform="linux", env=env)
    assert not (tmp_path / "home").exists()  # constructing creates nothing
    cfg = p.config_dir
    assert cfg == tmp_path / "home" / ".config" / "myapp" and cfg.is_dir()
    # every directory created on the way is private (HOME included: it did not exist)
    for q in (tmp_path / "home", tmp_path / "home" / ".config", cfg):
        assert stat.S_IMODE(q.stat().st_mode) == 0o700, q
    assert not (tmp_path / "home" / ".cache").exists()
    log_dir = p.log_dir
    assert log_dir.is_dir() and stat.S_IMODE(log_dir.stat().st_mode) == 0o700
    # an existing directory keeps its mode
    (tmp_path / "home" / ".cache").mkdir(mode=0o755)
    (tmp_path / "home" / ".cache").chmod(0o755)
    assert stat.S_IMODE(p.cache_dir.parent.stat().st_mode) == 0o755
    assert stat.S_IMODE(p.cache_dir.stat().st_mode) == 0o700


@pytest.mark.skipif(sys.platform == "win32", reason="computes Linux paths from a POSIX HOME")
def test_paths_refuse_file_in_the_way(tmp_path: Path) -> None:
    (tmp_path / ".config").mkdir()
    (tmp_path / ".config" / "myapp").write_text("x")
    p = d.AppPaths("myapp", platform="linux", env={"HOME": str(tmp_path)})
    with pytest.raises(ValidationError):
        _ = p.config_dir


# ----------------------------------------------------------------- settings


def test_settings_round_trip_and_atomic_file(tmp_path: Path) -> None:
    path = tmp_path / "cfg" / "settings.json"
    s = d.Settings(path)
    assert s.get("missing", 5) == 5 and s.as_dict() == {} and not path.exists()
    s.set("theme", "dark")
    s.update({"size": [1, 2.5, None, True]}, nested={"a": {"b": (1, 2)}})
    assert json.loads(path.read_text()) == {
        "theme": "dark",
        "size": [1, 2.5, None, True],
        "nested": {"a": {"b": [1, 2]}},
    }
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    # returned values are copies
    got = s.get("nested")
    got["a"]["b"].append(3)
    assert s.get("nested") == {"a": {"b": [1, 2]}}
    assert s.delete("theme") is True and s.delete("theme") is False
    assert "theme" not in s and len(s) == 2
    other = d.Settings(path)
    assert other.as_dict() == s.as_dict()
    s["k"] = 1
    assert s["k"] == 1
    del s["k"]
    with pytest.raises(KeyError):
        del s["k"]
    # no temp files left behind
    assert sorted(p.name for p in path.parent.iterdir()) == ["settings.json"]


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        -float("inf"),
        {1: "x"},
        {"a": {(1, 2): 1}},
        object(),
        b"x",
        {1, 2},
    ],
)
def test_settings_reject_non_json(tmp_path: Path, value: Any) -> None:
    s = d.Settings(tmp_path / "s.json")
    with pytest.raises(ValidationError):
        s.set("k", value)
    assert not (tmp_path / "s.json").exists()


@pytest.mark.parametrize("key", ["", 1, None, "x" * 257])
def test_settings_reject_bad_keys(tmp_path: Path, key: Any) -> None:
    s = d.Settings(tmp_path / "s.json")
    with pytest.raises(ValidationError):
        s.set(key, 1)
    with pytest.raises(ValidationError):
        s.update({key: 1})


def test_settings_size_cap(tmp_path: Path) -> None:
    s = d.Settings(tmp_path / "s.json", max_bytes=200)
    s.set("a", "x")
    with pytest.raises(ValidationError, match="max_bytes"):
        s.set("big", "y" * 500)
    assert s.as_dict() == {"a": "x"}  # unchanged in memory and on disk
    assert json.loads((tmp_path / "s.json").read_text()) == {"a": "x"}


def test_settings_failed_write_keeps_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = d.Settings(tmp_path / "s.json")
    s.set("a", 1)

    def boom(fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(d.os, "fsync", boom)
    with pytest.raises(OSError, match="disk full"):
        s.set("a", 2)
    monkeypatch.undo()
    assert s.get("a") == 1
    assert json.loads((tmp_path / "s.json").read_text()) == {"a": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["s.json"]


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b'{"secret": "hunter2"', "invalid JSON"),
        (b'["secret-in-list"]', "not a JSON object"),
        (b'{"secret": NaN}', "non-finite"),
        (b"\xff\xfe secret", "not UTF-8"),
        (b'{"secret": "' + b"z" * 300 + b'"}', "larger than"),
    ],
)
def test_settings_corrupt_file_moved_aside_without_content_in_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, content: bytes, reason: str
) -> None:
    path = tmp_path / "settings.json"
    path.write_bytes(content)
    s = d.Settings(path, max_bytes=256)
    with caplog.at_level(logging.WARNING, logger="neutralino.ui.desktop"):
        assert s.as_dict() == {}
    aside = [p for p in tmp_path.iterdir() if p.name.startswith("settings.json.corrupt-")]
    assert len(aside) == 1 and aside[0].read_bytes() == content
    assert not path.exists()
    text = caplog.text
    assert reason in text and aside[0].name in text
    assert "secret" not in text and "hunter2" not in text
    s.set("fresh", True)
    assert json.loads(path.read_text()) == {"fresh": True}


def test_settings_second_corruption_gets_distinct_name(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    for _ in range(2):
        path.write_text("{")
        d.Settings(path).as_dict()
    assert len([p for p in tmp_path.iterdir() if ".corrupt-" in p.name]) == 2


def test_settings_concurrent_updates(tmp_path: Path) -> None:
    s = d.Settings(tmp_path / "s.json")
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            for i in range(25):
                s.set(f"t{n}-{i}", i)
                s.update({"shared": n})
        except BaseException as e:  # pragma: no cover - reported below
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    on_disk = json.loads((tmp_path / "s.json").read_text())
    assert on_disk == s.as_dict()
    assert len(on_disk) == 8 * 25 + 1
    assert [p.name for p in tmp_path.iterdir()] == ["s.json"]


def test_settings_subscribe(tmp_path: Path) -> None:
    s = d.Settings(tmp_path / "s.json")
    seen: list[d.SettingsChange] = []
    unsubscribe = s.subscribe(seen.append)
    s.subscribe(lambda c: 1 / 0)  # a failing subscriber is logged, not raised
    s.set("a", 1)
    s.set("a", 1)  # no change -> no write, no event
    s.update(a=2, b=[1])
    s.delete("a")
    s.clear()
    assert [(dict(c.changed), c.removed) for c in seen] == [
        ({"a": 1}, frozenset()),
        ({"a": 2, "b": [1]}, frozenset()),
        ({}, frozenset({"a"})),
        ({}, frozenset({"b"})),
    ]
    unsubscribe()
    s.set("c", 3)
    assert len(seen) == 4


def test_settings_reload_sees_external_write(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    s = d.Settings(path)
    s.set("a", 1)
    path.write_text('{"a": 7}')
    assert s.get("a") == 1
    s.reload()
    assert s.get("a") == 7


# ----------------------------------------------------------------- geometry


def test_geometry_sanitize_and_options() -> None:
    assert d.sanitize_geometry({"width": 5, "height": 99999, "x": 10, "y": -20}) == {
        "width": 160,
        "height": 16384,
        "x": 10,
        "y": -20,
    }
    assert d.sanitize_geometry({"width": 800, "height": 600, "x": 10**6, "y": 0}) == {
        "width": 800,
        "height": 600,
    }
    assert d.sanitize_geometry({"width": True, "height": 600, "maximized": 1}) == {}
    assert d.sanitize_geometry("junk") == {}
    assert d.sanitize_geometry({"width": 800, "height": 600, "x": 1, "y": 2}, position=False) == {
        "width": 800,
        "height": 600,
    }
    opts = d.geometry_window_options(
        {"width": 800, "height": 600, "x": 1, "y": 2, "maximized": True}
    )
    assert opts == {"width": 800, "height": 600, "x": 1, "y": 2, "center": False, "maximize": True}


@pytest.mark.parametrize(
    ("env", "platform", "expected"),
    [
        ({"WAYLAND_DISPLAY": "wayland-0"}, "linux", True),
        ({"WAYLAND_DISPLAY": "wayland-0", "GDK_BACKEND": "x11"}, "linux", False),
        ({"GDK_BACKEND": "wayland,x11"}, "linux", True),
        ({"XDG_SESSION_TYPE": "wayland"}, "linux", True),
        ({"DISPLAY": ":0"}, "linux", False),
        ({"WAYLAND_DISPLAY": "wayland-0"}, "darwin", False),
    ],
)
def test_wayland_detection(env: dict[str, str], platform: str, expected: bool) -> None:
    assert d.is_wayland(env, platform) is expected


class FakeWindow:
    def __init__(self) -> None:
        self.size = {"width": 800, "height": 600}
        self.pos = {"x": 10, "y": 20}
        self.maximized = False
        self.minimized = False
        self.calls: list[str] = []
        self.fail: BaseException | None = None

    async def _rec(self, name: str) -> None:
        self.calls.append(name)
        if self.fail is not None:
            raise self.fail

    async def get_size(self) -> dict[str, int]:
        await self._rec("getSize")
        return dict(self.size)

    async def get_position(self) -> dict[str, int]:
        await self._rec("getPosition")
        return dict(self.pos)

    async def is_maximized(self) -> bool:
        await self._rec("isMaximized")
        return self.maximized

    async def is_minimized(self) -> bool:
        await self._rec("isMinimized")
        return self.minimized


async def test_geometry_tracker_debounces_and_final_save(tmp_path: Path) -> None:
    store = d.Settings(tmp_path / "g.json")
    win = FakeWindow()
    t = d.GeometryTracker(store, position=True, interval=0.01)
    t.start(lambda: win)
    for _ in range(200):
        if store.get("main"):
            break
        await asyncio.sleep(0.01)
    assert store.get("main") == {"width": 800, "height": 600, "x": 10, "y": 20}
    # a move is saved only after it is stable for two polls
    win.pos = {"x": 300, "y": 40}
    for _ in range(200):
        if store.get("main")["x"] == 300:
            break
        await asyncio.sleep(0.01)
    assert store.get("main") == {"width": 800, "height": 600, "x": 300, "y": 40}
    # maximized keeps the normal size/position for the next start
    win.maximized = True
    win.size = {"width": 1280, "height": 1024}
    await t.stop(lambda: win)
    assert store.get("main") == {"width": 800, "height": 600, "x": 300, "y": 40, "maximized": True}


async def test_geometry_tracker_wayland_no_position(tmp_path: Path) -> None:
    store = d.Settings(tmp_path / "g.json")
    win = FakeWindow()
    t = d.GeometryTracker(store, position=False, interval=60)
    await t.stop(lambda: win)
    assert store.get("main") == {"width": 800, "height": 600}
    assert "getPosition" not in win.calls


async def test_geometry_tracker_minimized_not_saved(tmp_path: Path) -> None:
    store = d.Settings(tmp_path / "g.json")
    win = FakeWindow()
    win.minimized = True
    await d.GeometryTracker(store, position=True).stop(lambda: win)
    assert store.get("main") is None


async def test_geometry_tracker_permission_refusal_disables(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = d.Settings(tmp_path / "g.json")
    win = FakeWindow()
    win.fail = NativeError("NE_RT_NATPRME", "Missing permission", method="window.isMinimized")
    t = d.GeometryTracker(store, position=True, interval=0.01)
    with caplog.at_level(logging.WARNING):
        t.start(lambda: win)
        for _ in range(100):
            if t._disabled:
                break
            await asyncio.sleep(0.01)
        await t.stop(lambda: win)
    assert t._disabled and store.get("main") is None
    assert "window.getSize" in caplog.text


# ------------------------------------------------------------- validation


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/a?b=c&d=%20e#frag",
        "http://localhost:8080/",
        "HTTPS://EXAMPLE.ORG",
        "http://[::1]:3000/x",
        "mailto:someone@example.org?subject=Hi%20there",
        "https://example.org/(a)!*,;=+'~",
    ],
)
def test_url_accepted(url: str) -> None:
    assert d.check_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "javascript:alert(1)",
        "data:text/html,<script>",
        "vscode://open",
        "ftp://example.org",
        "neutralino://x",
        "//example.org",
        "example.org",
        "https:/example.org",
        "https://",
        "https://user:pw@example.org",
        'https://example.org/"; rm -rf ~; "',
        "https://example.org/$(id)",
        "https://example.org/`id`",
        "https://example.org/a\\b",
        "https://example.org/a b",
        "https://example.org/\n",
        "https://exämple.org",
        "https://example.org/%zz",
        "mailto:",
        "",
        "https://" + "a" * 9000,
        123,
    ],
)
def test_url_rejected(url: Any) -> None:
    with pytest.raises(ValidationError):
        d.check_url(url)


def test_filters_normalized() -> None:
    assert d.normalize_filters(
        [("Images", ["png", "jpg"]), {"name": "All", "extensions": ["*"]}]
    ) == [
        {"name": "Images", "extensions": ["png", "jpg"]},
        {"name": "All", "extensions": ["*"]},
    ]
    assert d.normalize_filters(None) is None
    assert d.normalize_filters([]) is None


@pytest.mark.parametrize(
    "filters",
    [
        "png",
        [("Images", "png")],
        [("Images", [".png"])],
        [("Images", ["*.png"])],
        [("Images", ["p g"])],
        [("Images", ["png;rm"])],
        [("Images", ["png", 1])],
        [("Images", [])],
        [("", ["png"])],
        [("Bad\nname", ["png"])],
        [("Images",)],
        [{"name": "x"}],
        [{"name": "x", "extensions": ["png"], "extra": 1}],
        [("x", ["png"])] * 33,
        [("x", ["png"] * 65)],
    ],
)
def test_filters_rejected(filters: Any) -> None:
    with pytest.raises(ValidationError):
        d.normalize_filters(filters)


def test_desktop_routes() -> None:
    assert ui.desktop_routes("open_url") == ["os.open"]
    assert "clipboard.readText" in ui.desktop_routes()
    with pytest.raises(ValidationError):
        ui.desktop_routes("nope")


# ------------------------------------------------------- native routing


class FakeNs:
    def __init__(
        self, log: list[tuple[str, tuple[Any, ...], dict[str, Any]]], results: dict[str, Any]
    ) -> None:
        self._log, self._results = log, results

    def __getattr__(self, name: str) -> Any:
        async def call(*args: Any, **kw: Any) -> Any:
            self._log.append((name, args, kw))
            r = self._results.get(name)
            if isinstance(r, BaseException):
                raise r
            return r

        return call


class FakeNative:
    def __init__(self, **results: Any) -> None:
        self.log: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.os = FakeNs(self.log, results)
        self.clipboard = FakeNs(self.log, results)


async def test_helpers_route_to_native_api() -> None:
    fake = FakeNative(
        show_open_dialog=["/a.png", "/b.jpg"],
        show_save_dialog="",
        show_folder_dialog="/dir",
        show_message_box="YES",
        read_text="clip",
    )
    h = d.DesktopHelpers(lambda: fake)  # type: ignore[arg-type,return-value]
    assert (
        await h.open_file("Pick", filters=[("Images", ["png", "jpg"])], default_path=Path("/x"))
        == "/a.png"
    )
    assert await h.open_file(multiple=True) == ["/a.png", "/b.jpg"]
    assert await h.save_file("Save", force_overwrite=True) is None
    assert await h.select_folder() == "/dir"
    assert await h.confirm("Q", "Sure?") is True
    assert await h.message_box("T", "M", buttons="OK_CANCEL", icon="WARNING") == "YES"
    await h.notify_native("Done", "Body")
    assert await h.clipboard_text() == "clip"
    await h.set_clipboard_text("hello")
    await h.open_url("https://example.org/")
    names = [(n, a) for n, a, _ in fake.log]
    assert names == [
        ("show_open_dialog", ()),
        ("show_open_dialog", ()),
        ("show_save_dialog", ()),
        ("show_folder_dialog", ()),
        ("show_message_box", ("Q", "Sure?", "YES_NO", "QUESTION")),
        ("show_message_box", ("T", "M", "OK_CANCEL", "WARNING")),
        ("show_notification", ("Done", "Body", "INFO")),
        ("read_text", ()),
        ("write_text", ("hello",)),
        ("open", ("https://example.org/",)),
    ]
    kw0 = fake.log[0][2]
    assert kw0["title"] == "Pick" and kw0["multi_selections"] is False
    assert kw0["filters"] == [{"name": "Images", "extensions": ["png", "jpg"]}]
    assert kw0["default_path"] == str(Path("/x"))  # native separators
    assert kw0["timeout"] == d.DIALOG_TIMEOUT
    assert fake.log[1][2]["multi_selections"] is True
    assert fake.log[2][2]["force_overwrite"] is True


async def test_helpers_validate_before_native_call() -> None:
    fake = FakeNative()
    h = d.DesktopHelpers(lambda: fake)  # type: ignore[arg-type,return-value]
    with pytest.raises(ValidationError):
        await h.open_url("file:///etc/passwd")
    with pytest.raises(ValidationError):
        await h.open_file(filters=[("x", [".png"])])
    with pytest.raises(ValidationError):
        await h.message_box("t", "m", buttons="MAYBE")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        await h.notify_native("t", "m", icon="SMILE")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        await h.open_file("t\x00")
    with pytest.raises(ValidationError):
        await h.set_clipboard_text(b"bytes")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        await h.open_file(multiple="yes")  # type: ignore[call-overload]
    assert fake.log == []
    assert await h.open_file() is None  # empty result = cancelled


async def test_helpers_permission_error_names_route() -> None:
    fake = FakeNative(open=NativeError("NE_RT_NATPRME", "Missing permission", method="os.open"))
    h = d.DesktopHelpers(lambda: fake)  # type: ignore[arg-type,return-value]
    with pytest.raises(NativeError) as ei:
        await h.open_url("https://example.org")
    assert ei.value.code == "NE_RT_NATPRME"
    assert "native_allow_list=['os.open'" in str(ei.value)
    other = FakeNative(open=NativeError("NE_OS_X", "boom"))
    with pytest.raises(NativeError, match="NE_OS_X: boom"):
        await d.DesktopHelpers(lambda: other).open_url("https://example.org")  # type: ignore[arg-type,return-value]


# ------------------------------------------------------- facade wiring


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="asserts the Linux XDG layout; Windows: %APPDATA%, macOS: ~/Library",
)
def test_facade_app_id_and_paths(tmp_path: Path) -> None:
    env = {"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path / "cfg")}
    app = ui.Application(title="My Tool", env=env)
    assert app.app_id == "my_tool"
    assert app.paths.location("config") == tmp_path / "cfg" / "my_tool"
    assert not (tmp_path / "cfg").exists()
    app.settings.set("x", 1)
    assert json.loads((tmp_path / "cfg" / "my_tool" / "settings.json").read_text()) == {"x": 1}
    assert app.settings is app.settings
    assert app.settings.path == tmp_path / "cfg" / "my_tool" / "settings.json"
    assert app.remember_geometry is False


def test_settings_path_is_a_documented_read_only_property(tmp_path: Path) -> None:
    """UI-001: the settings file path is reachable (and listed by help())."""
    s = d.Settings(tmp_path / "s.json")
    assert s.path == tmp_path / "s.json"
    assert isinstance(d.Settings.__dict__["path"], property)
    assert "settings file" in (d.Settings.path.__doc__ or "")
    with pytest.raises(AttributeError):
        s.path = tmp_path / "other.json"  # type: ignore[misc]


def test_facade_explicit_app_id_sets_application_id(tmp_path: Path) -> None:
    app = ui.AsyncApplication(title="T", app_id="org.example.tool", env={"HOME": str(tmp_path)})
    assert app.app_id == "org.example.tool"
    assert app.native._config_arg == {"applicationId": "org.example.tool"}
    app.native.base_config = app.native._load_base_config()  # what start() does
    cfg = app.native.build_config("ext")
    assert cfg["applicationId"] == "org.example.tool"
    with pytest.raises(ValidationError):
        ui.Application(app_id="../x")
    with pytest.raises(ValidationError, match="differs"):
        ui.Application(app_id="a", config={"applicationId": "b"})


def test_facade_config_application_id_used(tmp_path: Path) -> None:
    cfg_file = tmp_path / "neutralino.config.json"
    cfg_file.write_text(json.dumps({"applicationId": "org.example.fromfile"}))
    app = ui.Application(title="Ignored", config=cfg_file, env={"HOME": str(tmp_path)})
    assert app.app_id == "org.example.fromfile"
    assert app.native.async_app._config_arg == cfg_file  # unchanged: the core reads it
    app2 = ui.Application(app_id="org.example.fromfile", config=str(cfg_file), env={"HOME": "/h"})
    assert app2.native.async_app._config_arg == cfg_file.__fspath__()


def test_facade_without_title_uses_core_derived_id() -> None:
    app = ui.AsyncApplication(env={"HOME": "/h"})
    assert app.app_id == app.native._default_application_id()


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the Wayland size-only rule applies on Linux only"
)
def test_facade_remember_geometry_restores_from_state(tmp_path: Path) -> None:
    env = {"HOME": str(tmp_path), "DISPLAY": ":9"}
    first = ui.AsyncApplication(title="Geo", env=env, remember_geometry=True, width=400, height=300)
    assert first.remember_geometry
    store = d.Settings(first.paths.location("state") / d.GEOMETRY_FILE)
    store.set("main", {"width": 900, "height": 700, "x": 50, "y": 60})
    app = ui.AsyncApplication(
        title="Geo",
        env=env,
        remember_geometry=True,
        width=400,
        height=300,
        native_allow_list=["os.open"],
    )
    w = app.native.window_overrides()
    assert (w["width"], w["height"], w["x"], w["y"]) == (900, 700, 50, 60)
    assert w["useSavedState"] is False and w["center"] is False
    app.native.base_config = app.native._load_base_config()
    cfg = app.native.build_config("ext")
    assert set(d.GEOMETRY_ROUTES) | {"os.open"} <= set(cfg["nativeAllowList"])
    # Wayland: size only
    wl = ui.AsyncApplication(
        title="Geo", env={**env, "WAYLAND_DISPLAY": "wayland-0"}, remember_geometry=True
    )
    w2 = wl.native.window_overrides()
    assert (w2["width"], w2["height"]) == (900, 700) and "x" not in w2
    # the user's own allow list in the config is left alone (both in one place is an error)
    own = ui.AsyncApplication(
        title="Geo", env=env, remember_geometry=True, config={"nativeAllowList": ["app.*"]}
    )
    assert own.native._native_allow_list is None
    star = ui.AsyncApplication(title="Geo", env=env, remember_geometry=True, native_allow_list="*")
    assert star.native._native_allow_list == "*"


def test_blocking_helpers_need_running_app_and_refuse_loop_thread() -> None:
    app = ui.Application(title="T", env={"HOME": "/h"})
    with pytest.raises(StartupError):
        app.clipboard_text()

    class FakeRunner:
        loop = None

        def run(self, coro: Any, timeout: float | None) -> Any:  # pragma: no cover
            raise AssertionError("must not run")

    app.native._runner = FakeRunner()  # type: ignore[assignment]

    async def on_loop() -> None:
        with pytest.raises(RuntimeError, match=r"await app.desktop.open_file"):
            app.open_file("x")
        with pytest.raises(RuntimeError, match="open_url"):
            app.open_url("https://example.org")

    asyncio.run(on_loop())
    app.native._runner = None


def test_blocking_helpers_run_on_runner() -> None:
    app = ui.Application(title="T", env={"HOME": "/h"})
    fake = FakeNative(read_text="abc", show_open_dialog=["/f"])
    app._desktop = d.DesktopHelpers(lambda: fake)  # type: ignore[arg-type,return-value]

    class Runner:
        def __init__(self) -> None:
            self.timeouts: list[float | None] = []

        def run(self, coro: Any, timeout: float | None) -> Any:
            self.timeouts.append(timeout)
            return asyncio.run(coro)

    runner = Runner()
    app.native._runner = runner  # type: ignore[assignment]
    try:
        assert app.clipboard_text() == "abc"
        assert app.open_file(multiple=True) == ["/f"]
        with pytest.raises(ValidationError):
            app.open_url("javascript:alert(1)")
    finally:
        app.native._runner = None
    assert runner.timeouts == [None, None, None]
