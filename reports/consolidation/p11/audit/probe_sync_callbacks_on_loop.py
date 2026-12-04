"""P11 probe: sync DataTable providers and sync form validators run on the event-loop thread
(docs/ui.md: 'sync callbacks run on worker threads (they may block)')."""
import asyncio, sys, threading, time
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[4] / "tests" / "unit" / "ui"))
from test_ui_forms_p04 import FakeCore, FakeWindow
from neutralino import ui
from neutralino.execution import ExecutionEngine

async def main():
    loop_thread = threading.get_ident()
    w = FakeWindow(FakeCore(ExecutionEngine()))
    seen = {}
    def provider(q):
        seen["provider_on_loop"] = threading.get_ident() == loop_thread
        time.sleep(0.3)  # a slow query
        return ui.TablePage(rows=[{"id": 1}], total=1)
    def validator(v):
        seen["validator_on_loop"] = threading.get_ident() == loop_thread
        return None
    table = ui.DataTable(columns=[{"key": "id", "title": "ID"}], provider=provider, row_key="id")
    form = ui.Form()
    with form:
        name = ui.TextInput(name="n", validator=validator)
    ticks = 0
    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01); ticks += 1
    t = asyncio.ensure_future(ticker())
    await asyncio.sleep(0.05); before = ticks
    await table.handle_query({"offset": 0, "limit": 10}, w)
    print("loop ticks during a 0.3 s provider call:", ticks - before, "(~30 expected if not blocked)")
    await form.handle_submit({name.id: "x"}, w)
    t.cancel()
    print(seen)
asyncio.run(main())
