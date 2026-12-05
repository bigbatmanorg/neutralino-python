"""examples/native/system_info.py without a runtime: a failing route is named and
the rest of the page still shows (VERIFY-CI-001).

The pinned runtime's ``computer.getDisks`` throws (NE_RT_NATRTER) on every Linux
host that has a whole block device without a ``device`` link, such as LVM
(``dm-*``) or zram swap: upstream hwinfo calls ``std::filesystem::canonical`` on
``<disk>/device``. The example must still show the other facts there.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from neutralino import NativeError, ui

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "native" / "system_info.py"
GIB = 1024**3


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("system_info_example_unit", EXAMPLE)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class FakeComputer:
    def __init__(self, disks: list[dict[str, Any]] | BaseException) -> None:
        self._disks = disks

    async def get_os_info(self) -> dict[str, Any]:
        return {"name": "Linux", "version": "6.8.0-0", "description": "x"}

    async def get_cpu_info(self) -> dict[str, Any]:
        return {"model": "CPU X", "physicalCores": 4, "logicalThreads": 8}

    async def get_kernel_info(self) -> dict[str, Any]:
        return {"variant": "Linux", "version": "6.8.0-0"}

    async def get_arch(self) -> str:
        return "x64"

    async def get_memory_info(self) -> dict[str, Any]:
        return {"physical": {"total": 8 * GIB, "available": 4 * GIB}}

    async def get_disks(self) -> list[dict[str, Any]]:
        if isinstance(self._disks, BaseException):
            raise self._disks
        return self._disks


class FakeNative:
    def __init__(self, computer: FakeComputer) -> None:
        self.computer = computer


class StandIn:
    """What build() uses of the application: page() and native."""

    def __init__(self, native: FakeNative) -> None:
        self._app = ui.AsyncApplication(title="System information")
        self.native = native

    def page(self, route: str) -> Any:
        return self._app.page(route)


async def _refresh(disks: list[dict[str, Any]] | BaseException) -> dict[str, ui.Component]:
    mod = _load()
    comps = mod.build(StandIn(FakeNative(FakeComputer(disks))))
    button = comps["refresh"]
    ev = button._on_client_event("click", {})  # pyright: ignore[reportPrivateUsage]
    await button.handlers("click")[0].fn(ev)
    return comps


async def test_refresh_lists_disks() -> None:
    disk = {"id": 0, "mountPoint": "/dev/sda1", "total": 100 * GIB}
    comps = await _refresh([disk])
    assert comps["status"].get_prop("text") == "1 disks"
    info = comps["info"].get_prop("text")
    assert "os: Linux 6.8.0-0" in info and "disk /dev/sda1: 100.0 GiB" in info


async def test_failing_get_disks_keeps_the_other_facts_and_names_the_route() -> None:
    err = NativeError("NE_RT_NATRTER", "Native method execution error occurred")
    comps = await _refresh(err)
    assert comps["status"].get_prop("text") == "disks unavailable: NE_RT_NATRTER"
    info = comps["info"].get_prop("text")
    assert "os: Linux 6.8.0-0" in info and "memory: 8.0 GiB physical" in info
    assert "disks: computer.getDisks failed (NE_RT_NATRTER)" in info
