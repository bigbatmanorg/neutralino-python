"""Error reporting: Python and page errors in one list, a local report with redaction.

Run: uv run python examples/patterns/error_reporting.py

Two sources feed one bounded list: failures of Python callbacks arrive through
``app.on_error`` and uncaught errors of the page through the exposed function
``report_page_error`` (``error_reporting.mjs`` registers the window listeners).
Every message is redacted first (home directory, e-mail addresses, ``key=value``
secrets, bearer tokens). "Send report" does not send anything anywhere: it writes
one JSON bundle (environment, application, the errors) into the application's
state directory through ``filesystem.writeFile`` and shows where, so the user can
attach it to a bug report. The example makes no network request.
"""

from __future__ import annotations

import json
import platform
import re
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any

from neutralino import ui

ROUTES = ["filesystem.writeFile"]
PAGE_MODULE = "error_reporting.mjs"  # next to this file; added in main()
MAX_ERRORS = 50
SECRET = re.compile(
    r"(?i)\b(password|passwd|token|secret|api[_-]?key|authorization)\b(\s*[=:]\s*)(?:bearer\s+)?\S+"
)
BEARER = re.compile(r"(?i)\bbearer\s+[\w.~+/=-]+")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def redact(text: str, home: str | None = None) -> str:
    """Remove what must not leave the machine from an error message."""
    home = home if home is not None else str(Path.home())
    if home and home != "/":
        text = text.replace(home, "~")
    text = SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}<redacted>", text)
    text = BEARER.sub("Bearer <redacted>", text)  # a bearer token on its own
    return EMAIL.sub("<email>", text)[:300]


class Reporter:
    def __init__(self, app: ui.AsyncApplication) -> None:
        self.app = app
        self.errors: deque[dict[str, Any]] = deque(maxlen=MAX_ERRORS)
        self.view: ui.State[list[str]] = ui.State([])

    def add(self, source: str, message: str) -> None:
        entry = {"source": source, "message": redact(message), "at": time.strftime("%H:%M:%S")}
        self.errors.append(entry)
        self.view.set([f"[{e['source']}] {e['message']}" for e in self.errors])

    def bundle(self) -> dict[str, Any]:
        return {
            "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "application": {"id": self.app.app_id},
            "environment": {
                "python": platform.python_version(),
                "system": platform.system(),
                "machine": platform.machine(),
                "frozen": bool(getattr(sys, "frozen", False)),
            },
            "errors": list(self.errors),
        }

    async def send(self) -> Path:
        """Write the report; nothing is sent over any network."""
        directory = self.app.paths.ensure("state") / "reports"
        directory.mkdir(exist_ok=True)
        path = directory / f"report-{time.strftime('%Y%m%d-%H%M%S')}-{len(self.errors)}.json"
        await self.app.native.filesystem.write_file(path, json.dumps(self.bundle(), indent=2))
        return path


def build(app: ui.AsyncApplication) -> dict[str, Any]:
    rep = Reporter(app)

    @app.expose()
    def report_page_error(kind: str, message: str) -> None:
        """Called by ``error_reporting.mjs`` for uncaught errors and promise rejections."""
        rep.add("page", f"{str(kind)[:20]}: {str(message)[:300]}")

    app.on_error(lambda window, err: rep.add("python", f"{type(err).__name__}: {err}"))

    def explode(ev: ui.Event) -> None:
        raise RuntimeError("handler failed for ada@example.com with password=hunter2")

    async def send(ev: ui.Event) -> None:
        status.update(text=f"report written to {await rep.send()}")

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Error reporting", order=3)
        with ui.Group():
            fail = ui.Button("Fail in Python", on_click=explode, color="red", variant="light")
            trigger = ui.CustomComponent("error-trigger")
        listing = ui.Code("", block=True)
        send_button = ui.Button("Send report", on_click=send)
        status = ui.Text("no report written", size="xs", dimmed=True)
        rep.view.bind(listing, "text", lambda lines: "\n".join(lines) or "no errors")
    return {
        "reporter": rep, "fail": fail, "trigger": trigger, "listing": listing,
        "send": send_button, "status": status,
    }  # fmt: skip


async def main() -> None:
    app = ui.AsyncApplication(
        title="Error reporting", width=520, height=360, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    app.add_js_module(PAGE_MODULE)  # relative paths start at this file's directory
    await app.run()


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
