"""F04 crash test: a real Designer service process is killed between edits and
at each step of a save; a fresh service restores the draft, the project
validates, and no edit is lost (A-F04-03)."""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from neutralino.designer import DesignerService
from neutralino.designer._service import DRAFT_FILE
from neutralino.development.design_project import DesignProject

CHILD = r"""
import sys
from neutralino.designer import DesignerService
from neutralino.development import project as txn

root, mode, kill_at = sys.argv[1:4]
svc = DesignerService()
rev = svc.open(root)["revision"]

def insert(nid, index):
    node = {"id": nid, "type": "Button", "props": {"label": nid}}
    return {"op": "insert_node", "page": "main", "parent": "root", "slot": "children",
            "index": index, "node": node}

def hold(point):
    if point == kill_at:
        print("at " + point, flush=True)
        sys.stdin.readline()  # killed here

for i in range(3):
    rev = svc.edit(rev, [insert(f"n{i}", i)])["revision"]
    print(f"edited n{i}", flush=True)
    if mode == "edits" and kill_at == f"n{i}":
        sys.stdin.readline()  # killed here, before the next edit
if mode == "save":
    txn._STEP = hold
    svc.save()
print("done", flush=True)
sys.stdin.readline()
"""

EDITS = ["n0", "n1", "n2"]


def _run_until(root: Path, mode: str, kill_at: str, line: str) -> None:
    proc = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(root), mode, kill_at],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    lines: queue.Queue[str] = queue.Queue()

    def pump() -> None:
        assert proc.stdout is not None
        for out in proc.stdout:
            lines.put(out.strip())
        lines.put("<eof>")

    threading.Thread(target=pump, daemon=True).start()
    seen: list[str] = []
    try:
        while True:
            got = lines.get(timeout=60)  # deadline: the child is a few edits long
            seen.append(got)
            assert got != "<eof>", (seen, proc.stderr.read() if proc.stderr else "")
            if got == line:
                break
    finally:
        proc.kill()  # SIGKILL on POSIX: no cleanup runs in the child
        proc.wait(timeout=30)
        if proc.stdin:
            proc.stdin.close()


def _children(doc: dict[str, object]) -> list[str]:
    pages = doc["pages"]
    assert isinstance(pages, list)
    return [c["id"] for c in pages[0]["root"].get("children", [])]  # type: ignore[index]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    DesignerService().new(str(tmp_path / "app"), "Crash")
    return tmp_path / "app"


def _recover(root: Path) -> list[str]:
    """Open with a fresh service, restore any draft, return the page's
    children; the project must validate before and after the save."""
    svc = DesignerService()
    st = svc.open(str(root))
    errors = [d for d in DesignProject(root).validate() if d.get("severity") != "warning"]
    assert errors == []
    if st["draft"] is not None:
        svc.restore_draft(True)
    got = _children(svc.state()["doc"])
    svc.save()
    errors = [d for d in DesignProject(root).validate() if d.get("severity") != "warning"]
    assert errors == [] and not (root / DRAFT_FILE).exists()
    return got


@pytest.mark.parametrize("after", [1, 2, 3])
def test_killed_between_edits_loses_nothing(root: Path, after: int) -> None:
    _run_until(root, "edits", f"n{after - 1}", f"edited n{after - 1}")
    assert _recover(root) == EDITS[:after]


@pytest.mark.parametrize("step", ["prepared", "applying", "applied_1", "published", "committed"])
def test_killed_during_save_loses_nothing(root: Path, step: str) -> None:
    _run_until(root, "save", step, f"at {step}")
    assert DesignProject(root).project.pending()  # killed inside the transaction
    assert (root / DRAFT_FILE).exists()
    assert _recover(root) == EDITS
    on_disk = json.loads((root / "design/project.json").read_text("utf-8"))
    assert _children(on_disk) == EDITS
