"""Like smoke_app.py, but grab until two consecutive screen grabs are identical (deadline 10 s)."""
import hashlib, importlib.util, subprocess, sys, time
from pathlib import Path
app_py, shot = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, str(app_py.parent))
spec = importlib.util.spec_from_file_location("t", app_py); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
app = mod.app; app.start()
try:
    app.wait_for_window(timeout=60); t1 = time.monotonic(); prev = None
    while True:
        subprocess.run(["import", "-window", "root", shot], check=True)
        h = hashlib.sha256(Path(shot).read_bytes()).hexdigest()
        if h == prev or time.monotonic() - t1 > 10:
            break
        prev = h
    print("stable after", round(time.monotonic() - t1, 2), "s")
finally:
    print("shutdown:", app.shutdown())
