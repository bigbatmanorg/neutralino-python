"""Headless and live project editing through ``neutralino mcp`` (F08-04):
a real STDIO session creates, edits, validates, generates, tests and builds,
while an open Designer (``DesignerService``) notices the agent's revisions."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from neutralino import runtime
from neutralino.designer._service import DesignerService
from neutralino.errors import RpcError

from .test_stdio import call, server_env, session

WRITE = ("--allow-write",)
EXEC = ("--allow-write", "--allow-exec", "--interpreter", "current")


async def wait_job(c: Client, job_id: str, deadline: float = 120) -> dict[str, Any]:
    end = time.monotonic() + deadline
    while True:
        job = (await call(c, "get_execution_status", job_id=job_id))["job"]
        if job["status"] not in ("running", "cancelling"):
            return job
        assert time.monotonic() < end, f"job {job_id} still {job['status']} after {deadline}s"
        await asyncio.sleep(0.1)


async def log_text(c: Client, job_id: str) -> str:
    lines = (await call(c, "get_logs", job_id=job_id))["lines"]
    return "\n".join(line["text"] for line in lines)


def rename(page: str, title: str) -> list[dict[str, Any]]:
    return [{"op": "update_page", "page": page, "title": title}]


async def test_headless_designer_project_create_edit_validate_generate(tmp_path: Path) -> None:
    async with session(tmp_path, *WRITE) as c:
        plan = await call(c, "plan_project", name="Board", template="designer")
        made = await call(
            c, "create_project", project="board", name="Board", template="designer",
            plan_id=plan["plan_id"],
        )  # fmt: skip
        assert made["ok"] and made["kind"] == "designer"
        info = await call(c, "get_project", project="board")
        assert info["kind"] == "designer" and info["revision"] == 1
        design = await call(c, "get_design", project="board")
        page = design["design"]["pages"][0]["id"]
        r = await call(
            c, "apply_commands", project="board", expected_revision=1,
            commands=rename(page, "Agent title"), transaction_id="tx-1",
        )  # fmt: skip
        assert r["revision"] == 2 and r["written"]
        again = await call(
            c, "apply_commands", project="board", expected_revision=1,
            commands=rename(page, "Agent title"), transaction_id="tx-1",
        )  # fmt: skip
        assert again["revision"] == 2  # a retried transaction commits once
        stale = await call(
            c, "apply_commands", project="board", expected_revision=1,
            commands=rename(page, "Late"), transaction_id="tx-2",
        )  # fmt: skip
        assert stale["error"]["code"] == "STALE_REVISION"
        bad = await call(
            c, "apply_commands", project="board", expected_revision=2,
            commands=[{"op": "update_page", "page": "nope", "title": "x"}],
        )  # fmt: skip
        assert bad["error"]["code"] == "NOT_FOUND" and bad["error"]["details"]["diagnostics"]
        assert (await call(c, "get_design", project="board"))["revision"] == 2
        assert (await call(c, "validate_project", project="board"))["valid"] is True
        preview = await call(c, "preview_generation", project="board")
        assert preview["plan"]["ok"] is True
        assert all(f["operation"] != "conflict" for f in preview["plan"]["files"])
        # a hand edit of a generated module is a conflict, not silently overwritten
        ui = next(f["path"] for f in preview["plan"]["files"] if f["path"].endswith("ui/main.py"))
        target = tmp_path / "ws" / "board" / ui
        target.write_text("# my edit\n", "utf-8")
        assert (await call(c, "validate_project", project="board"))["valid"] is False
        gen = await call(c, "generate_source", project="board")
        assert gen["error"]["code"] == "CONFLICT"
        assert target.read_text("utf-8") == "# my edit\n"
        w = await call(
            c, "write_project_source", project="board", path=ui, content="x = 1\n",
            expected_sha256=None,
        )  # fmt: skip
        assert w["error"]["code"] == "NOT_ALLOWED"
        forced = await call(c, "generate_source", project="board", force=[ui])
        assert forced["ok"] and ui in forced["written"]
        assert "Agent title" in target.read_text("utf-8")
        found = await call(
            c, "discover_functions", project="board", target="board/functions/__init__.py"
        )
        assert found["ok"], found


async def test_open_designer_notices_agent_revisions_and_refuses_stale_saves(
    tmp_path: Path,
) -> None:
    async with session(tmp_path, *WRITE) as c:
        assert (await call(c, "create_project", project="live", name="Live", template="designer"))[
            "ok"
        ]
        root = tmp_path / "ws" / "live"
        gui = DesignerService()
        state = gui.open(str(root))
        page = state["doc"]["pages"][0]["id"]
        assert state["revision"] == 1 and gui.external()["changed"] is False
        # the user edits in the Designer (unsaved) while the agent commits a batch
        gui.edit(state["revision"], rename(page, "From the GUI"))
        r = await call(
            c, "apply_commands", project="live", expected_revision=1,
            commands=rename(page, "From the agent"),
        )  # fmt: skip
        assert r["revision"] == 2
        ext = gui.external()
        assert ext == {"changed": True, "disk_revision": 2}
        assert gui.state()["external"]["changed"] is True
        with pytest.raises(RpcError) as e:
            gui.save()  # would overwrite the agent's revision
        assert e.value.code == "CONFLICT" and e.value.details["reason"] == "STALE_REVISION"
        design = (await call(c, "get_design", project="live"))["design"]
        assert design["pages"][0]["title"] == "From the agent"  # nothing was overwritten
        # the user discards and reloads: now the GUI is at the agent's revision
        state = gui.reload(discard=True)
        assert state["revision"] == 2 and state["doc"]["pages"][0]["title"] == "From the agent"
        # the GUI saves; the agent's next batch at the old revision is refused
        gui.edit(2, rename(page, "GUI again"))
        assert gui.save()["saved_revision"] == 3
        stale = await call(
            c, "apply_commands", project="live", expected_revision=2,
            commands=rename(page, "Agent late"),
        )  # fmt: skip
        assert stale["error"]["code"] == "STALE_REVISION"
        info = await call(c, "get_project", project="live")
        assert info["revision"] == 3 and info["changed_outside"] == []


async def test_code_managed_app_edit_test_stop_and_build_jobs(tmp_path: Path) -> None:
    async with session(tmp_path, *EXEC) as c:
        made = await call(c, "create_project", project="tool", name="Tool", template="blank")
        assert made["ok"] and "tests/test_app.py" in made["created"], made
        # an agent edit with the hash it read; the test proves jobs are offline by default
        test = (
            "import os\n\n\ndef test_jobs_run_offline() -> None:\n"
            '    assert os.environ.get("UV_OFFLINE") == "1"\n'
        )
        w = await call(
            c, "write_project_source", project="tool", path="tests/test_offline.py", content=test
        )
        assert w["ok"], w
        job = (await call(c, "test_application", project="tool"))["job"]
        done = await wait_job(c, job["id"])
        text = await log_text(c, job["id"])
        assert done["status"] == "succeeded", text[-3000:]
        assert " passed" in text and " failed" not in text, text[-2000:]
        # a long job is stopped through the tool (its process group is cancelled)
        slow = "import time\n\n\ndef test_slow() -> None:\n    time.sleep(120)\n"
        await call(
            c, "write_project_source", project="tool", path="tests/test_slow.py", content=slow
        )
        job = (await call(c, "test_application", project="tool"))["job"]
        stopped = await call(c, "stop_application", job_id=job["id"])
        assert stopped["ok"], stopped
        assert (await wait_job(c, job["id"], 30))["status"] == "cancelled"
        listed = (await call(c, "get_execution_status"))["jobs"]
        assert [j["status"] for j in listed] == ["succeeded", "cancelled"]
        missing = await call(c, "get_logs", job_id="j99")
        assert missing["error"]["code"] == "NOT_FOUND"
        # build: a portable directory under dist/, reported with sha256
        if "NEUTRALINO_RUNTIME" not in server_env():
            try:
                runtime.resolve_binary()
            except Exception as e:
                pytest.skip(f"BLOCKED: no Neutralino runtime for the build job ({e})")
        job = (await call(c, "build_application", project="tool"))["job"]
        done = await wait_job(c, job["id"], 300)
        text = await log_text(c, job["id"])
        assert done["status"] == "succeeded", text[-3000:]
        arts = await call(c, "list_artifacts", job_id=job["id"])
        assert arts["artifacts"], arts
        assert all(a["path"] for a in arts["artifacts"])
