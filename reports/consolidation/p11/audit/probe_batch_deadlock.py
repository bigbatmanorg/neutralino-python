"""P11 probe: `with app.batch():` holds the global TREE_LOCK across user code. A sync
handler (worker thread) that changes a component and then waits for the loop inside
the batch (any blocking native call / input.get_value()) freezes the loop: the flush
the change scheduled blocks on TREE_LOCK, so the loop never serves the wait."""
import asyncio, threading, time, sys
from types import SimpleNamespace
from neutralino import ui
from neutralino.ui._app import _batch
from neutralino.ui._session import WindowSession

class FakeEndpoint:
    async def invoke(self, method, payload, peer=None, timeout=None):
        return {"ok": True}

async def main():
    loop = asyncio.get_running_loop()
    core = SimpleNamespace(builders={}, limits=ui.UiLimits(), theme={})
    w = WindowSession(core, main=True)
    page = w.current_page()
    with page:
        label = ui.Text("a")
    w.mount(FakeEndpoint(), "peer-1", loop)
    result = {}
    def handler():  # what a sync on_click handler does on a worker thread
        with _batch():
            label.text = "b"
            fut = asyncio.run_coroutine_threadsafe(asyncio.sleep(0), loop)  # stands in for a blocking native call
            try:
                fut.result(timeout=3)
                result["native call"] = "completed"
            except Exception as e:
                result["native call"] = f"{type(e).__name__} after 3 s (loop was blocked)"
    t0 = time.monotonic()
    th = threading.Thread(target=handler); th.start()
    # the loop keeps running its own work; measure how long it is frozen
    await asyncio.sleep(0.01)
    t1 = time.monotonic()
    await asyncio.sleep(0)
    while th.is_alive():
        await asyncio.sleep(0.01)
    print(result, "loop frozen ~%.1f s" % (time.monotonic() - t1))
asyncio.run(main())
