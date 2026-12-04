"""The runtime's locale next to Python's (``os.getLocaleInfo``).

Run: uv run python examples/native/locale.py

"Compare" shows the locale, language and region the runtime reports, the locale
and encoding Python resolved and the time zone names, so differences (for
example a runtime started with another ``LANG``) are visible side by side.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import os
import sys

# This file is called locale.py, like the standard library module. Run as a script its
# own directory is first on sys.path, so drop it before anything imports ``locale``.
here = os.path.dirname(os.path.abspath(__file__))  # noqa: PTH100, PTH120
sys.path[:] = [p for p in sys.path if p != here]

import asyncio  # noqa: E402
import locale as pylocale  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

from neutralino import NativeError, ui  # noqa: E402

ROUTES = ["os.getLocaleInfo"]


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Locale", order=3)
        status = ui.Text("ready")
        out = ui.Code("", block=True)

        async def compare(ev: ui.Event) -> None:
            try:
                info = await app.native.os.get_locale_info()
            except NativeError as err:
                status.update(text=f"failed: {err.code}")
                return
            py_locale, py_encoding = pylocale.getlocale()
            out.update(
                text=f"runtime locale: {info['locale']}\n"
                f"runtime language: {info['language']}\n"
                f"runtime region: {info['region']}\n"
                f"python locale: {py_locale}\n"
                f"python encoding: {py_encoding}\n"
                f"time zone: {', '.join(time.tzname)}"
            )
            status.update(text="compared")

        compare_b = ui.Button("Compare", on_click=compare)
    return {"status": status, "out": out, "compare": compare_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Locale", width=480, height=360, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
