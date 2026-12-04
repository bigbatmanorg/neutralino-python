"""Python calls the page: named functions the page registers, Python awaits.

Run: uv run python examples/patterns/python_calls_page.py

A ``ui.CustomComponent`` is the page's side of the conversation. Its
``command(name, data)`` is the table of functions Python may call (a confirm
dialog, reading the draft the user is typing); ``await component.request(name,
data)`` returns the JSON result. Calls are bounded by ``UiLimits.patch_timeout``
(``TIMEOUT`` when the page does not answer), fail with ``DISCONNECTED`` when no
page is mounted, and stop waiting when the awaiting task is cancelled.
``ask`` below wraps a request with its own deadline and a friendly default.

The page module (``add_js_module``) registers the component. See
``python_calls_page.mjs`` next to this file for a complete one.
"""

from __future__ import annotations

import asyncio
from typing import Any

from neutralino import RpcError, ui

PAGE_MODULE = "python_calls_page.mjs"  # next to this file; added in main()


async def ask(
    page: ui.CustomComponent, name: str, data: Any = None, *, timeout: float = 5.0
) -> Any:
    """``request`` with a deadline; ``None`` when the page does not answer in time."""
    try:
        return await asyncio.wait_for(page.request(name, data), timeout)
    except (TimeoutError, RpcError) as err:
        if isinstance(err, RpcError) and err.code not in ("TIMEOUT", "DISCONNECTED"):
            raise
        return None


def build(
    app: ui.Application | ui.AsyncApplication,
) -> tuple[ui.CustomComponent, ui.Text, ui.Textarea]:
    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Python calls the page", order=3)
        page = ui.CustomComponent("page-functions")
        draft = ui.Textarea(placeholder="Write a draft")
        result = ui.Text("nothing asked yet")

        async def delete(ev: ui.Event) -> None:
            answer = await ask(page, "confirm", {"message": "Delete everything?"})
            result.update(text="deleted" if answer and answer.get("ok") else "kept")

        ui.Button("Delete...", on_click=delete, color="red")
    return page, result, draft


def main() -> None:
    app = ui.Application(title="Python calls the page", width=420, height=240)
    build(app)
    app.add_js_module(PAGE_MODULE)  # relative paths start at this file's directory
    app.run()


if __name__ == "__main__":
    main()
