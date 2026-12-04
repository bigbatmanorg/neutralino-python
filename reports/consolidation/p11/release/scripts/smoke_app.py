"""Start a template app.py (module-level ``app``), wait until its page has
rendered, screenshot the display, shut down. Usage: smoke_app.py APP_PY SHOT"""

import importlib.util
import subprocess
import time
import sys
from pathlib import Path

app_py, shot = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, str(app_py.parent))
spec = importlib.util.spec_from_file_location("smoke_target", app_py)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
app = mod.app
app.start()
try:
    w = app.wait_for_window(timeout=60)
    print("rendered:", w.environment is not None, "route:", w.route)
    # WebKitGTK presents the first frame a little after return (UI-002): grab
    # until the screen shows a page (antialiased text: many colours; the
    # spinner has about 100, an empty frame 1), deadline 5 s.
    deadline = time.monotonic() + 5
    while True:
        subprocess.run(["import", "-window", "root", shot], check=True)
        colors = int(subprocess.run(["identify", "-format", "%k", shot], capture_output=True, text=True, check=True).stdout)
        if colors >= 200 or time.monotonic() > deadline:
            break
    print("screen colours:", colors, "after", round(5 - (deadline - time.monotonic()), 2), "s")
finally:
    code = app.shutdown()
    print("shutdown:", code)
