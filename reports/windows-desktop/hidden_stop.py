"""Probe: does the Windows runtime exit on app.exit (graceful stop)?"""
import asyncio, logging, sys, time
from neutralino import AsyncApplication

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

async def run(hidden: bool) -> None:
    app = AsyncApplication(mode="window", window_options={"hidden": hidden},
                           native_allow_list=["computer.getArch"])
    await app.start()
    print("arch", await app.computer.get_arch())
    t0 = time.monotonic()
    raw = await app.client.invoke_native_raw("app.exit", {}) if "--raw" in sys.argv else None
    if raw is not None:
        print("raw app.exit ->", raw.data)
        try:
            await asyncio.wait_for(app.process.wait(), 8)  # type: ignore[union-attr]
            print("exited after raw app.exit in", round(time.monotonic() - t0, 2), "s")
        except Exception as e:
            print("did not exit after raw app.exit:", type(e).__name__)
    await app.shutdown()
    print(f"hidden={hidden}: stop took {time.monotonic() - t0:.2f}s, exit code {app.process.exit_code if app.process else None}")

for hidden in (True, False):
    asyncio.run(run(hidden))
