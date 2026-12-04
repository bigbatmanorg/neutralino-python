"""P11 probe: two concurrent submissions of one Form while an async validator awaits."""
import asyncio, sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[4] / "tests" / "unit" / "ui"))
from test_ui_forms_p04 import FakeCore, FakeWindow  # noqa: E402
from neutralino import ui
from neutralino.execution import ExecutionEngine

async def main():
    engine = ExecutionEngine()
    w = FakeWindow(FakeCore(engine))
    calls = []
    async def slow_check(value):
        await asyncio.sleep(0.05)
        return None
    async def on_submit(ev):
        calls.append(dict(ev.values))
    form = ui.Form(on_submit=on_submit)
    with form:
        name = ui.TextInput(name="name", validator=slow_check)
    r = await asyncio.gather(form.handle_submit({name.id: "a"}, w), form.handle_submit({name.id: "b"}, w))
    print("results:", r)
    print("on_submit calls:", len(calls), calls)
    await engine.shutdown(grace=0.1)
asyncio.run(main())
