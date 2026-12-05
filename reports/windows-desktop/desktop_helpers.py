"""Windows: desktop helpers natively (paths, settings, clipboard helper, geometry restore)."""
import asyncio, json, os, sys
from pathlib import Path
from neutralino import ui

APP_ID = "org.example.wincheck"

async def run(n: int) -> dict:
    app = ui.AsyncApplication(title="NP desktop", app_id=APP_ID, remember_geometry=True, width=480, height=320,
                              native_allow_list=ui.desktop_routes("clipboard_text", "set_clipboard_text") + ["window.move", "window.setSize"])
    with app.page("/"), ui.Stack():
        ui.Text(f"run {n}")
    await app.start()
    await asyncio.wait_for(app.wait_for_window(), 60)
    w = app.native.window if hasattr(app, "native") else app.client.window
    out: dict = {}
    if n == 1:
        out["paths"] = {k: str(getattr(app.paths, k)) for k in ("data_dir", "config_dir", "cache_dir", "state_dir", "log_dir")}
        app.settings.set("theme", "dark")
        await app.desktop.set_clipboard_text("desktop helper ✓")
        out["clipboard"] = await app.desktop.clipboard_text()
        await w.set_size(width=700, height=500)
        await w.move(210, 160)
        await asyncio.sleep(3.5)  # two stable polls
    else:
        out["settings"] = app.settings.get("theme")
        out["size"] = await w.get_size()
        out["position"] = await w.get_position()
    await app.shutdown()
    geo = app.paths.state_dir / "window-geometry.json"
    out["geometry_file"] = json.loads(geo.read_text()) if geo.is_file() else None
    return out

r1 = asyncio.run(run(1)); r2 = asyncio.run(run(2))
print(json.dumps({"run1": r1, "run2": r2}, indent=1, ensure_ascii=False))
