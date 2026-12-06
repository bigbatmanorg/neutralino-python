"""Shared helpers of the F09 budget tests and the private-Wayland flows.

``perf_designer`` is the Designer harness of ``tests/ui/test_designer_native.py``
(``designer()``) with one extra test module on the page, ``perf_probe.mjs``
(frame timing and DOM-dispatched input), reached through ``Probe.op``. With
``wayland=True`` the harness's X11 window lookup is skipped: the window lives on
the private Wayland compositor, which the Xvfb tools cannot see.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

import tests.ui.test_designer_native as tdn
from tests.support import native

PROBE = Path(__file__).with_name("perf_probe.mjs")
PROBE_TAG = '<script type="module" src="./perf_probe.mjs"></script>'

# Leaf node kinds of the representative project (cycled), each with valid props.
LEAVES: tuple[tuple[str, Callable[[int], dict[str, Any]]], ...] = (
    ("Title", lambda i: {"text": f"Section {i}", "order": 3}),
    ("Text", lambda i: {"text": f"Line {i}"}),
    ("Button", lambda i: {"label": f"Act {i}"}),
    ("TextInput", lambda i: {"label": f"Field {i}", "value": ""}),
    ("Checkbox", lambda i: {"label": f"Opt {i}"}),
    ("Badge", lambda i: {"text": f"B{i}"}),
)


def big_nodes(total: int) -> list[dict[str, Any]]:
    """``total`` nodes: ``total // 10`` Stack groups of 9 mixed leaves each."""
    out: list[dict[str, Any]] = []
    for g in range(total // 10):
        kids = []
        for k in range(9):
            kind, props = LEAVES[(g * 9 + k) % len(LEAVES)]
            kids.append({"id": f"n{g}_{k}", "type": kind, "props": props(g * 9 + k)})
        out.append({"id": f"g{g}", "type": "Stack", "props": {}, "children": kids})
    return out


def pct(xs: list[float], p: float) -> float:
    """Nearest-rank percentile ``p`` (0-100) of ``xs``."""
    s = sorted(xs)
    return s[min(len(s) - 1, round(p / 100 * (len(s) - 1)))]


@dataclass
class Probe:
    d: tdn.Designer
    peer: str

    async def op(self, name: str, /, **params: Any) -> Any:
        return await self.d.app.frontend.invoke(f"perf.{name}", params, peer=self.peer, timeout=30)


@contextlib.asynccontextmanager
async def perf_designer(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    wayland: bool = False,
) -> AsyncIterator[tuple[tdn.Designer, Probe]]:
    hello: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    stage = tdn.staged_overlay

    def overlay(tmp: Path) -> Path:
        dst = stage(tmp)
        shutil.copy(PROBE, dst / PROBE.name)
        index = (dst / "index.html").read_text("utf-8")
        (dst / "index.html").write_text(
            index.replace("</head>", f"  {PROBE_TAG}\n</head>"), "utf-8"
        )
        return dst

    expose_all = tdn.expose_methods

    def expose_methods(expose: Callable[[str, Callable[..., Any]], Any], *a: Any) -> None:
        def perf_hello(peer: str) -> bool:
            if not hello.done():
                hello.get_loop().call_soon_threadsafe(
                    lambda: hello.done() or hello.set_result(peer)
                )
            return True

        expose("perf_hello", perf_hello)
        expose_all(expose, *a)

    monkeypatch.setattr(tdn, "staged_overlay", overlay)
    monkeypatch.setattr(tdn, "expose_methods", expose_methods)
    if wayland:
        monkeypatch.setattr(tdn, "toplevel", lambda display, title: "wayland")
    async with tdn.designer(sandbox, runtime_bin, project, tmp_path) as d:
        peer = await asyncio.wait_for(hello, 60)
        yield d, Probe(d, peer)
