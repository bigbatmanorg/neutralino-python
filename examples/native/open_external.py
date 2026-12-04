"""Hand a URL or a file to the operating system (``os.open``).

Run: uv run python examples/native/open_external.py

``os.open`` asks the desktop to open a URL in the default browser or a file
with its default program. The example validates first: only ``http://`` and
``https://`` URLs without whitespace or quotes, or a path of a file inside the
sandbox directory it creates. Nothing is launched unless "Really open it" is
switched on: with the switch off the page only shows what would be opened.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from neutralino import NativeError, ui

ROUTES = ["os.open"]
URL = re.compile(r"https?://[^\s\"'`<>\\]+")


def check(target: str, root: Path) -> str | None:
    """The string to hand to the OS, or ``None`` when ``target`` is not acceptable."""
    if URL.fullmatch(target) and urlsplit(target).hostname:
        return target
    path = (root / target).resolve() if not target.startswith("/") else Path(target).resolve()
    if path.is_relative_to(root.resolve()) and path.is_file():
        return str(path)
    return None


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-open-external-"))
    root.mkdir(parents=True, exist_ok=True)
    (root / "readme.txt").write_text("sample\n")

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Open externally", order=3)
        ui.Text(f"Sandbox: {root}", size="xs", dimmed=True)
        target = ui.TextInput(label="URL or file in the sandbox", value="https://example.com/")
        real = ui.Switch(label="Really open it", checked=False)
        status = ui.Text("ready")

        async def open_it(ev: ui.Event) -> None:
            value = target.value if isinstance(target.value, str) else ""
            ok = check(value, root)
            if ok is None:
                status.update(text="refused: only http(s) URLs and sandbox files")
                return
            if real.checked is not True:
                status.update(text=f"would open: {ok}")
                return
            try:
                await app.native.os.open(ok)
            except NativeError as err:
                status.update(text=f"open failed: {err.code}")
                return
            status.update(text=f"handed to the system: {ok}")

        open_b = ui.Button("Open", on_click=open_it)
    return {"target": target, "real": real, "status": status, "open": open_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Open externally", width=520, height=320, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
