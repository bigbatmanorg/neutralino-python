"""Numpy Updates: a managed-install app with a compiled dependency that updates itself.

The window shows the running version, a matrix statistic computed with NumPy, and the
user's journal (``journal.jsonl`` in the install root, beside ``versions/``: it belongs to
the user and survives installs, updates and rollbacks).

Command-line switches (for scripts and tests):
  --auto      confirm a healthy start, check for an update, stage it, append the outcome to
              the journal and quit
  --restart   with --auto: after staging, relaunch into the staged version (UpdateManager.relaunch)
Without switches the window stays open; the user can check and stage with a button.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

from neutralino import ui
from neutralino.updates import UpdateError, UpdateManager, UpdateResult, UpdateStatus, load_config

HERE = Path(__file__).resolve().parent
CONFIG = load_config(HERE / "app.toml")
INSTALLED = "NEUTRALINO_UPDATE_ROOT" in os.environ
VERSION = os.environ.get("NEUTRALINO_UPDATE_VERSION") or CONFIG.app.version


def matrix_stat() -> float:
    m = np.arange(1, 10, dtype=np.float64).reshape(3, 3) + np.eye(3)
    return round(float(np.linalg.det(m)), 6)  # det([[2,2,3],[4,6,6],[7,8,10]]) = -2.0


def journal_path(updates: UpdateManager) -> Path:
    return updates.paths.root / "journal.jsonl"


def append_journal(updates: UpdateManager, entry: dict) -> None:
    path = journal_path(updates)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"version": VERSION, "pid": os.getpid(), "t": time.time(), **entry}) + "\n")


def check_and_stage(updates: UpdateManager) -> UpdateResult:
    try:
        result = updates.check()
        if result.status is UpdateStatus.AVAILABLE and INSTALLED:
            result = updates.download_and_stage(result)
        return result
    except UpdateError as err:
        return UpdateResult(UpdateStatus.ERROR, VERSION, error=err)


async def main_async(argv: list[str]) -> bool:
    updates = UpdateManager(CONFIG)
    app = ui.AsyncApplication(
        title=f"Numpy Updates {VERSION}", app_id=CONFIG.app.id, width=640, height=420,
        profile="restricted",
    )
    restart = {"wanted": False}
    stat = matrix_stat()
    previous = []
    if journal_path(updates).exists():
        previous = journal_path(updates).read_text("utf-8").splitlines()

    with app.page("/"), ui.Stack(gap="sm", p="lg"):
        ui.Title(f"Numpy Updates {VERSION}", order=2)
        ui.Text(f"NumPy {np.__version__}: det(M) = {stat}")
        ui.Text(f"Journal: {len(previous)} earlier launch(es) recorded in {journal_path(updates).name} (install folder)", size="sm")
        status = ui.Text("Installed copy" if INSTALLED else "Source run: updates are not staged", size="sm")
        source = ui.TextInput(label="Update source", value=CONFIG.updates.url or "", read_only=True)

        async def on_check() -> None:
            result = await asyncio.to_thread(check_and_stage, updates)
            status.text = f"{result.status.value}: {result.latest_version or ''} {result.message or ''}"

        ui.Button("Check for updates", on_click=on_check)

    await app.start()
    try:
        await app.wait_for_window(timeout=60)
        # the window exists before the page renders; a round trip to a field proves the page is up
        await asyncio.wait_for(source.fetch_value(), 60)
        confirmed = updates.confirm_healthy() if INSTALLED else False
        append_journal(updates, {"event": "ready", "numpy": np.__version__, "det": stat,
                                 "confirmed": confirmed, "python": sys.version.split()[0]})
        if "--auto" in argv:
            result = await asyncio.to_thread(check_and_stage, updates)
            append_journal(updates, {"event": "check", "status": result.status.value,
                                     "latest": result.latest_version,
                                     "error": type(result.error).__name__ if result.error else None})
            restart["wanted"] = "--restart" in argv and updates.pending_restart
            app.request_stop()
        await app.run()
    finally:
        await app.shutdown()
    return restart["wanted"]


def main() -> None:
    argv = sys.argv[1:]
    try:
        restart = asyncio.run(main_async(argv))
    except KeyboardInterrupt:  # Ctrl-C: the app has already shut down its runtime
        return
    if restart:
        # exec the install's launcher: the staged version starts now, as a trial
        UpdateManager(CONFIG).relaunch([a for a in argv if a != "--restart"])


if __name__ == "__main__":
    main()
