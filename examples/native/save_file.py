"""Export data to a file chosen with the native save dialog (``os.showSaveDialog``).

Run: uv run python examples/native/save_file.py

"Export CSV" and "Export JSON" show the system save dialog (suggesting a name
inside a sandbox directory the example creates), then Python writes the sample
table to the chosen path with ``filesystem.writeFile``. Nothing is written when
the dialog is cancelled, and nothing but the chosen path is ever written. The
dialog waits for the user (up to a day), not for the SDK's usual 30 second call
timeout.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import tempfile
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["os.showSaveDialog", "filesystem.writeFile"]
DIALOG_TIMEOUT = 24 * 3600.0
ROWS = [
    {"id": 1, "name": "Ada", "city": "London"},
    {"id": 2, "name": "Grace", "city": "New York"},
    {"id": 3, "name": "Zoë", "city": "Zürich"},
]


def as_csv(rows: list[dict[str, object]]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-save-file-"))
    root.mkdir(parents=True, exist_ok=True)

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Save a file", order=3)
        ui.Text(f"Dialogs start in: {root}", size="xs", dimmed=True)
        status = ui.Text("ready")
        saved = ui.Code("", block=True)
        ui.Table(
            data={
                "head": list(ROWS[0]),
                "body": [[str(v) for v in r.values()] for r in ROWS],
            }
        )

        async def export(kind: str) -> None:
            text = as_csv([dict(r) for r in ROWS]) if kind == "csv" else json.dumps(ROWS, indent=2)
            try:
                target = await app.native.os.show_save_dialog(
                    f"Export {kind.upper()}",
                    filters=[{"name": kind.upper(), "extensions": [kind]}],
                    default_path=root / f"people.{kind}",
                    timeout=DIALOG_TIMEOUT,
                )
                if not target:
                    status.update(text="cancelled, nothing written")
                    return
                await app.native.filesystem.write_file(target, text)
            except NativeError as err:
                status.update(text=f"export failed: {err.code}")
                return
            saved.update(text=target)
            status.update(text=f"wrote {len(text)} characters")

        async def csv_click(ev: ui.Event) -> None:
            await export("csv")

        async def json_click(ev: ui.Event) -> None:
            await export("json")

        with ui.Group(gap="xs"):
            csv_b = ui.Button("Export CSV", on_click=csv_click)
            json_b = ui.Button("Export JSON", on_click=json_click, variant="light")
    return {"status": status, "saved": saved, "csv": csv_b, "json": json_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Save a file", width=520, height=460, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
