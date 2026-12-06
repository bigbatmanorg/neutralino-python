"""The SDK runtime never imports the development services (spec 02:
"no dependency from runtime into editor/knowledge/MCP")."""

from __future__ import annotations

import json
import subprocess
import sys

RUNTIME_MODULES = [
    "neutralino",
    "neutralino.ui",
    "neutralino.api",
    "neutralino.application",
    "neutralino.rpc",
    "neutralino.execution",
    "neutralino.updates",
    "neutralino.updates.manager",
    "neutralino.windows",
]

PROBE = """
import importlib, json, sys
for name in {modules!r}:
    importlib.import_module(name)
import neutralino.ui as ui
app = ui.Application(title="probe")  # building an app (no window) stays runtime-only
dev = ("neutralino.development", "neutralino.designer", "neutralino.mcp", "neutralino.cli",
       "neutralino.devtools", "mcp", "httpx2", "httpx", "pywinpty", "winpty")
print(json.dumps(sorted(m for m in sys.modules if m in dev or m.startswith(tuple(d + "." for d in dev)))))
"""  # fmt: skip
# F07-04: the development services, the Designer, MCP and the optional extras
# (mcp, httpx2) are imported lazily: never by the runtime.


def test_runtime_imports_load_no_development_module() -> None:
    out = subprocess.run(
        [sys.executable, "-c", PROBE.format(modules=RUNTIME_MODULES)],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert json.loads(out.stdout.strip().splitlines()[-1]) == []


def test_devtools_facade_reexports_the_development_services() -> None:
    from neutralino import devtools
    from neutralino.development import packaging, processes, templates

    assert devtools.build is packaging.build
    assert devtools.Watcher is processes.Watcher
    assert devtools.scaffold is templates.scaffold
