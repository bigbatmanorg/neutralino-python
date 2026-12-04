"""Updater demo: an installed app that updates itself and rolls back a broken release.

Run (installed):  org.example.updaterdemo [--check-and-exit]      (see README.md)
Run (source):     python app.py        (needs NumPy; checks for updates but stages nothing)

The window shows the running version, a value computed with NumPy (a compiled dependency
that the managed installer put into this version's own venv), the configured update source
(``app.toml``: a loopback manifest URL here; ``sources/`` holds the public and private
GitHub variants) and a data file that belongs to the user, not to any version.

"Check for updates" asks the source for a newer release; in an installed copy it downloads,
verifies (size, SHA-256), unpacks it next to the running version and builds its venv from
the release's wheelhouse, offline. The staged version starts at the next launch, as a trial:
this app confirms it once its window is up. A version that exits before confirming is rolled
back at the launch after, and never offered again. "Restart now" relaunches into the staged
version on request. ``--check-and-exit`` does the confirm, check and stage without a click,
prints one line and stops (for scripts and tests).

A copy built with ``demo.py release VERSION --broken`` carries a ``BROKEN`` marker and exits
with status 3 before it opens a window, to show the rollback.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if (HERE / "BROKEN").exists():  # the deliberately broken demo release (demo.py --broken)
    print("updater-demo: this release is broken on purpose; exiting before the window opens")
    sys.exit(3)

import importlib  # noqa: E402

# The compiled dependency, imported after the broken-release switch (requirements.txt).
numpy: Any = importlib.import_module("numpy")

from neutralino import ui  # noqa: E402
from neutralino.updates import (  # noqa: E402
    UpdateError,
    UpdateManager,
    UpdateResult,
    UpdateStatus,
    load_config,
)

CONFIG = load_config(HERE / "app.toml")
INSTALLED = "NEUTRALINO_UPDATE_ROOT" in os.environ  # started by the install's launcher
VERSION = os.environ.get("NEUTRALINO_UPDATE_VERSION") or CONFIG.app.version
NUMPY_VALUE = int(numpy.arange(1, 11).prod() // 1000)  # 10! // 1000 = 3628


def describe_source() -> str:
    u = CONFIG.updates
    if not u.enabled:
        return "Updates are disabled"
    if u.provider == "github":
        return f"GitHub releases of {u.repository} (auth: {u.auth})"
    return f"Self-hosted manifest at {u.url}"


def user_notes(updates: UpdateManager) -> Path:
    """The user's data file next to the installed versions: created once, never changed by
    an update or a rollback."""
    path = updates.paths.root / "notes.txt"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"Synthetic notes, written once by version {VERSION}.\n", "utf-8")
    return path


def check_and_stage(updates: UpdateManager) -> UpdateResult:
    """Check; stage a newer release only in an installed copy (a source run just reports)."""
    try:
        result = updates.check()
        if result.status is UpdateStatus.AVAILABLE and INSTALLED:
            result = updates.download_and_stage(result)
        return result
    except UpdateError as err:
        return UpdateResult(UpdateStatus.ERROR, VERSION, error=err)


def summary(result: UpdateResult) -> str:
    if result.status is UpdateStatus.STAGED:
        return f"Version {result.latest_version} is ready: it starts at the next launch."
    if result.status is UpdateStatus.AVAILABLE:
        return f"Version {result.latest_version} is available (run the installed copy to stage)."
    if result.status is UpdateStatus.NO_UPDATE:
        return "No newer version."
    if result.status is UpdateStatus.QUARANTINED:
        return f"Version {result.latest_version} failed before and is not offered again."
    return result.message


def build(app: ui.AsyncApplication, updates: UpdateManager) -> dict[str, Any]:
    notes = user_notes(updates)
    state: dict[str, Any] = {"restart": False}

    async def check(ev: ui.Event) -> None:
        check_button.update(loading=True)
        result = await asyncio.to_thread(check_and_stage, updates)
        check_button.update(loading=False)
        status.update(text=summary(result))
        restart_button.update(disabled=not updates.pending_restart)

    def restart(ev: ui.Event) -> None:
        state["restart"] = True
        app.request_stop()

    with app.page("/"), ui.Stack(gap="sm", p="lg"):
        ui.Title(f"Updater demo {VERSION}", order=2)
        ui.Text(f"NumPy {numpy.__version__} says {NUMPY_VALUE}")
        ui.Text(describe_source(), size="sm")
        ui.Text("Installed copy" if INSTALLED else "Source run: updates are not staged",
                size="sm", dimmed=True)  # fmt: skip
        ui.Code(f"{notes}\n{notes.read_text('utf-8')}", block=True)
        with ui.Group():
            check_button = ui.Button("Check for updates", on_click=check)
            restart_button = ui.Button("Restart now", variant="light", on_click=restart,
                                       disabled=not updates.pending_restart)  # fmt: skip
        status = ui.Text("", size="sm")
    return {"check": check_button, "restart": restart_button, "status": status,
            "notes": notes, "state": state}  # fmt: skip


async def run(argv: list[str]) -> bool:
    """Run the window; True when the user asked to restart into a staged version."""
    updates = UpdateManager(CONFIG)
    app = ui.AsyncApplication(
        title=f"Updater demo {VERSION}", width=640, height=480, app_id="org_example_updaterdemo",
        profile="restricted",
    )  # fmt: skip
    view = build(app, updates)
    await app.start()
    try:
        await app.wait_for_window(timeout=60)
        confirmed = updates.confirm_healthy() if INSTALLED else False
        if "--check-and-exit" in argv:
            result = await asyncio.to_thread(check_and_stage, updates)
            print(f"updater-demo {VERSION}: confirmed={confirmed} check={result.status.value} "
                  f"latest={result.latest_version} {summary(result)}", flush=True)  # fmt: skip
            app.request_stop()
        await app.run()
    finally:
        await app.shutdown()
    return bool(view["state"]["restart"])


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    restart = asyncio.run(run(args))
    if restart:
        UpdateManager(CONFIG).relaunch([])  # replaces this process; False if nothing is pending


if __name__ == "__main__":
    main()
