"""Native message boxes (``os.showMessageBox``): every choice set and icon.

Run: uv run python examples/native/message_box.py

Pick a choice set (``OK``, ``OK_CANCEL``, ``YES_NO``, ``YES_NO_CANCEL``,
``RETRY_CANCEL`` or ``ABORT_RETRY_IGNORE``) and an icon (``INFO``, ``WARNING``,
``ERROR`` or ``QUESTION``), press "Show" and the page displays which button
was pressed. "Delete sample" is the confirm pattern: a ``YES_NO`` warning box
first, and only a ``YES`` removes the sample file the example created in a
sandbox directory (``filesystem.remove``). The box is modal and waits for the
user (up to a day), not for the SDK's usual 30 second call timeout.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["os.showMessageBox", "filesystem.remove", "filesystem.getStats"]
DIALOG_TIMEOUT = 24 * 3600.0
CHOICES = ["OK", "OK_CANCEL", "YES_NO", "YES_NO_CANCEL", "RETRY_CANCEL", "ABORT_RETRY_IGNORE"]
ICONS = ["INFO", "WARNING", "ERROR", "QUESTION"]


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-message-box-"))
    root.mkdir(parents=True, exist_ok=True)
    sample = root / "sample.txt"
    sample.write_text("sample\n")

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Message boxes", order=3)
        ui.Text(f"Sample file: {sample}", size="xs", dimmed=True)
        choice = ui.Select(label="Buttons", data=CHOICES, value="OK_CANCEL")
        icon = ui.Select(label="Icon", data=ICONS, value="QUESTION")
        status = ui.Text("ready")
        answer = ui.Text("")

        def picked(comp: ui.Select, default: str) -> str:
            value = comp.value
            return value if isinstance(value, str) else default

        async def show(ev: ui.Event) -> None:
            try:
                result = await app.native.os.show_message_box(
                    "Example",
                    "Which button do you press?",
                    picked(choice, "OK"),
                    picked(icon, "INFO"),
                    timeout=DIALOG_TIMEOUT,
                )
            except NativeError as err:
                status.update(text=f"box failed: {err.code}")
                return
            answer.update(text=f"answer: {result}")
            status.update(text="shown")

        async def delete(ev: ui.Event) -> None:
            try:
                result = await app.native.os.show_message_box(
                    "Delete sample",
                    f"Delete {sample.name}? This cannot be undone.",
                    "YES_NO",
                    "WARNING",
                    timeout=DIALOG_TIMEOUT,
                )
                if result != "YES":
                    status.update(text=f"kept (answer {result})")
                    return
                await app.native.filesystem.remove(sample)
            except NativeError as err:
                status.update(text=f"delete failed: {err.code}")
                return
            status.update(text="deleted")

        with ui.Group(gap="xs"):
            show_b = ui.Button("Show", on_click=show)
            delete_b = ui.Button("Delete sample", on_click=delete, color="red", variant="outline")
    return {
        "choice": choice, "icon": icon, "status": status, "answer": answer, "show": show_b,
        "delete": delete_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Message boxes", width=480, height=380, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
