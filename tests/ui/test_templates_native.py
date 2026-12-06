"""F06 on the real runtime (private Xvfb, WebKitGTK): a generated app template works.

``neutralino init --template script-gui`` writes a project; its own ``home``
page (imported from the generated package, unchanged) runs in a real window
on the pinned runtime. Pressing Run in the page calls the generated
``logic.word_count`` and the result appears in the page; a value typed in the
form reaches the function on the next Run.

Screenshots go to the test's temporary directory, or to
``$NEUTRALINO_F06_SHOTS`` when set (for reading them after a run).
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import logging
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from neutralino import cli, ui
from neutralino.development.apptemplates import TEMPLATES
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

TITLE = "Template F06 native"
PACKAGE = "template_native"


APP_TEMPLATES = tuple(t for t, v in TEMPLATES.items() if v.app)


def test_the_f06_app_templates_are_all_covered() -> None:
    assert len(APP_TEMPLATES) == 13 and "script-gui" in APP_TEMPLATES


@contextlib.contextmanager
def generated(tmp_path: Path, template: str) -> Iterator[Path]:
    """``neutralino init --template TEMPLATE`` into ``tmp_path``, importable
    as :data:`PACKAGE` while the block runs."""
    dest = tmp_path / "project"
    argv = ["init", str(dest), "--name", "Template Native", "--template", template]
    assert cli.main(argv) == 0
    with generated_import(dest):
        yield dest


@contextlib.contextmanager
def generated_import(dest: Path) -> Iterator[Path]:
    """The project in ``dest`` importable as :data:`PACKAGE` while the block runs."""
    sys.path.insert(0, str(dest))
    try:
        yield dest
    finally:
        sys.path.remove(str(dest))
        for name in [m for m in sys.modules if m == PACKAGE or m.startswith(f"{PACKAGE}.")]:
            del sys.modules[name]
        importlib.invalidate_caches()


@pytest.fixture
def project(tmp_path: Path) -> Iterator[Path]:
    with generated(tmp_path, "script-gui") as dest:
        assert (dest / PACKAGE / "logic.py").is_file()
        yield dest


def _capture(sandbox: native.Sandbox, path: Path) -> bytes:
    env = {**sandbox.env(), "DISPLAY": sandbox.display}
    found = subprocess.run(
        ["xdotool", "search", "--name", TITLE], env=env, capture_output=True, text=True, timeout=10
    ).stdout.split()
    wid = found[-1] if found else "root"
    subprocess.run(
        ["import", "-display", sandbox.display, "-window", wid, str(path)],
        check=True,
        timeout=30,
        capture_output=True,
    )
    return path.read_bytes()


async def screenshot(sandbox: native.Sandbox, path: Path) -> None:
    """Two equal, non-blank captures in a row: WebKit painted the state."""
    last = b""
    deadline = asyncio.get_running_loop().time() + 10
    while True:
        cur = await asyncio.to_thread(_capture, sandbox, path)
        if cur == last and len(cur) > 2000:
            return
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"{path.name}: the window did not settle")
        last = cur
        await asyncio.sleep(0.15)


def find(root: Any, kind: str, **props: Any) -> Any:
    def walk(c: Any) -> Iterator[Any]:
        yield c
        for k in getattr(c, "children", ()) or ():
            yield from walk(k)

    for c in walk(root):
        if type(c).__name__ == kind and all(c.get_prop(k) == v for k, v in props.items()):
            return c
    raise AssertionError(f"no {kind} {props}")


async def test_script_gui_template_runs_its_function_in_a_real_window(
    sandbox: native.Sandbox, runtime_bin: Path, project: Path, tmp_path: Path
) -> None:
    generated = importlib.import_module(f"{PACKAGE}.app")
    app = ui.AsyncApplication(
        title=TITLE,
        width=900,
        height=680,
        profile="restricted",
        runtime=runtime_bin,
        env=sandbox.env(),
    )
    app.add_js_module(DRIVER)
    app.page("/")(generated.home)  # the template's own page function
    shots = Path(os.environ.get("NEUTRALINO_F06_SHOTS") or tmp_path / "shots")
    shots.mkdir(parents=True, exist_ok=True)

    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    await s.drain()
    try:
        page = s.current_page()
        run = find(page, "Button", label="Run")
        output = find(page, "Code")
        error = find(page, "Text", c="red")
        top = find(page, "NumberInput", label="Top words")
        await until(lambda: drive(s, "exists", id=run.id))
        await screenshot(sandbox, shots / "01-form.png")

        # 1. Run in the page: the generated logic counts the sample text.
        await drive(s, "click", id=run.id)
        shown = await until(lambda: output.get_prop("text"), timeout=10)
        await drive(s, "waitText", id=output.id, text=shown, timeout=10000)  # in the page
        result = json.loads(shown)
        assert result["words"] == 12 and result["top"][0] == {"word": "the", "count": 3}
        await screenshot(sandbox, shots / "02-result.png")

        # 2. A field typed in the page reaches the function: top 2 lists two words.
        await drive(s, "setText", id=top.id, text="2")
        await drive(s, "flush")
        await s.drain()
        assert top.get_prop("value") == 2
        await drive(s, "click", id=run.id)
        shown = await until(lambda: (t := output.get_prop("text")) != shown and t, timeout=10)
        await drive(s, "waitText", id=output.id, text=shown, timeout=10000)
        assert [w["word"] for w in json.loads(shown)["top"]] == ["the", "dog"]
        assert error.get_prop("text") == ""
        await screenshot(sandbox, shots / "03-top-two.png")

        state = await drive(s, "state")
        assert state["errors"] == []
    finally:
        await app.shutdown()


ALL_FEATURES = ("logging", "tray", "icons", "updates", "settings", "theme", "multi_window")


def test_a_project_with_every_runtime_feature_passes_its_tests_and_starts(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``dashboard`` with every runtime feature: the project's own tests pass,
    and its ``features.setup``/``started`` run against the real runtime under
    a test profile. The update check goes to a fake GitHub on loopback
    (``[updates] github_url``), never to the network."""
    from tests.support.release_server import FakeServer

    profile = tmp_path / "profile"
    for var, sub in (
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_CACHE_HOME", "cache"),
        ("XDG_STATE_HOME", "state"),
    ):
        monkeypatch.setenv(var, str(profile / sub))
    for var in ("GH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    dest = tmp_path / "project"
    argv = ["init", str(dest), "--name", "Template Native", "--template", "dashboard"]
    argv += [x for f in (*ALL_FEATURES, "tests") for x in ("--feature", f)]
    assert cli.main([*argv, "--repo", "octo/all-features"]) == 0

    # 1. The project's own tests (offline, this interpreter and SDK).
    own = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=dest,
        env={**os.environ, "PYTHONPATH": str(dest)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        check=False,
    )
    assert own.returncode == 0, own.stdout[-3000:] + own.stderr[-3000:]
    assert " passed" in own.stdout and " skipped" not in own.stdout, own.stdout[-500:]

    root_logger = logging.getLogger()
    handlers, level = list(root_logger.handlers), root_logger.level
    with FakeServer("github") as github:
        github.add(
            "/api/v3/repos/octo/all-features/releases/latest",
            {"tag_name": "v0.1.0", "assets": []},
        )
        with (dest / "app.toml").open("a", encoding="utf-8") as f:
            f.write(f'github_url = "{github.url}"\n')  # [updates] is the last table
        monkeypatch.chdir(dest)  # the update manager reads ./app.toml
        with generated_import(dest):
            module = importlib.import_module(f"{PACKAGE}.app")
            features = importlib.import_module(f"{PACKAGE}.features")
            assert set(features.FEATURES) == set(ALL_FEATURES) - {"icons"}
            app = ui.Application(
                title=TITLE,
                app_id=module.META.id,
                width=1000,
                height=720,
                runtime=runtime_bin,
                env=sandbox.env(),
                **features.app_options("restricted"),
            )
            features.setup(app)
            app.page("/")(module.home)
            app.start()
            try:
                app.wait_for_window()
                features.started(app)  # tray, logging, background update checks
                deadline = time.monotonic() + 20
                while not any("/releases/latest" in r.path for r in github.requests):
                    assert time.monotonic() < deadline, "no update check reached the fake"
                    time.sleep(0.05)
                log_file = app.paths.log_dir / "app.log"
                # the app's paths follow its env: the sandbox's test home
                assert sandbox.home in log_file.parents
                assert "started" in log_file.read_text("utf-8")
            finally:
                app.shutdown()
                for h in root_logger.handlers[:]:
                    if h not in handlers:
                        root_logger.removeHandler(h)
                        h.close()
                root_logger.setLevel(level)
        assert {r.path for r in github.requests} == {
            "/api/v3/repos/octo/all-features/releases/latest"
        }


def _components(root: Any) -> Iterator[Any]:
    yield root
    for k in getattr(root, "children", ()) or ():
        yield from _components(k)


@pytest.mark.parametrize("template", APP_TEMPLATES)
async def test_every_app_template_renders_its_first_page(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path, template: str
) -> None:
    """Each template's own ``home`` page (from the generated package,
    unchanged) renders in a real window without page errors."""
    with generated(tmp_path, template):
        module = importlib.import_module(f"{PACKAGE}.app")
        app = ui.AsyncApplication(
            title=TITLE,
            width=1000,
            height=720,
            profile="restricted",
            runtime=runtime_bin,
            env=sandbox.env(),
        )
        app.add_js_module(DRIVER)
        app.page("/")(module.home)
        shots = Path(os.environ.get("NEUTRALINO_F06_SHOTS") or tmp_path / "shots")
        shots.mkdir(parents=True, exist_ok=True)
        await app.start()
        try:
            s = (await app.wait_for_window()).session
            await wait_driver(s)
            await s.drain()
            page = s.current_page()
            shown = [c for c in _components(page) if type(c).__name__ in ("Title", "Button")]
            assert shown, f"{template}: the first page has no title or button"
            for c in shown[:3]:  # rendered into the DOM, not only built in Python
                await until(lambda c=c: drive(s, "exists", id=c.id), timeout=10)
            await screenshot(sandbox, shots / f"template-{template}.png")
            state = await drive(s, "state")
            assert state["errors"] == [], f"{template}: {state['errors']}"
        finally:
            await app.shutdown()
