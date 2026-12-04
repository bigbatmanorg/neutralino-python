"""Multi-window: specs/12 example 2, then a settings window that stays open
and talks to the same Python functions over its own session.

Run: uv run python examples/multi_window/app.py
"""

from __future__ import annotations

import asyncio

from neutralino import AsyncApplication, RpcContext

SETTINGS: dict[str, str] = {"theme": "light"}


def register(app: AsyncApplication) -> None:
    @app.expose()
    def get_settings(ctx: RpcContext) -> dict[str, str]:
        return {**SETTINGS, "window": ctx.window}

    @app.expose()
    async def set_theme(theme: str, ctx: RpcContext) -> None:
        SETTINGS["theme"] = theme
        # tell every open page (each window is its own runtime session)
        targets = [app.frontend] + [w.frontend for w in app.windows]
        for fe in targets:
            for peer in fe.peers:
                await fe.notify("theme_changed", {"theme": theme}, peer=peer)


# Least privilege (ADR-017): the native routes this example calls from Python.
NATIVE_ALLOW_LIST = ["computer.getMemoryInfo", "window.setTitle"]


async def spec_example() -> None:
    # specs/12 example 2; the native routes it calls are allowed explicitly
    # (least-privilege default, ADR-017 amended / independent audit A04)
    async with AsyncApplication(
        resources="./frontend/dist",
        native_allow_list=NATIVE_ALLOW_LIST,
    ) as app:
        await app.window.set_title("Async app")
        memory = await app.computer.get_memory_info()
        print(memory)
        secondary = await app.windows.create(url="/settings.html", title="Settings")
        await secondary.focus()
        await secondary.close()


async def main() -> None:
    await spec_example()
    app = AsyncApplication(
        resources="./frontend/dist",
        title="Main window",
        width=700,
        height=480,
        native_allow_list=NATIVE_ALLOW_LIST,
    )
    register(app)
    async with app:
        await app.windows.create(url="/settings.html", title="Settings", width=420, height=360)
        await app.run()  # until the main window closes; owned windows close with it


if __name__ == "__main__":
    asyncio.run(main())
