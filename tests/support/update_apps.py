"""A small real application project for update tests (release builder + E2E).

``make_project(dest, version, behaviour)`` writes ``app.toml``, ``app.py`` and
a frontend whose page calls the backend's ``page_ready`` once the bridge is
ready. ``good`` versions then call ``UpdateManager.confirm_healthy()``, run one
background update check (staging what they find), record the outcome as JSON
in ``$UPDATES_E2E_STATUS`` and stop. ``broken`` versions exit with status 3
before starting the runtime (they never confirm).
"""

from __future__ import annotations

import shutil
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
APP_ID = "org.neutralinopython.updatese2e"
BRIDGE = REPO / "examples" / "hello_world" / "frontend" / "dist"

APP_PY = '''"""Update E2E app."""

import json
import os
import sys
from pathlib import Path

from neutralino import Application
from neutralino.updates import UpdateManager, load_config, start_background_checks

HERE = Path(__file__).resolve().parent
BEHAVIOUR = "@BEHAVIOUR@"
config = load_config(HERE / "app.toml")
status_dir = Path(os.environ["UPDATES_E2E_STATUS"])
if BEHAVIOUR == "broken":
    (status_dir / f"broken-{config.app.version}-{os.getpid()}").write_text("started")
    sys.exit(3)

updates = UpdateManager(config)
app = Application(resources="frontend", title="Updates E2E", width=400, height=300)
record = {"version": config.app.version, "root": os.environ.get("NEUTRALINO_UPDATE_ROOT")}


def finish(result):
    record["check"] = result.status.value
    record["latest"] = result.latest_version
    record["error"] = type(result.error).__name__ if result.error else None
    record["pending_restart"] = updates.pending_restart
    out = status_dir / f"run-{config.app.version}-{os.getpid()}.json"
    out.write_text(json.dumps(record))
    app.request_stop()


@app.expose()
def page_ready(title: str) -> bool:
    record["page_title"] = title
    record["confirmed"] = updates.confirm_healthy()
    start_background_checks(app, updates, initial_delay=0, interval=0, on_result=finish)
    return True


if __name__ == "__main__":
    app.run()
'''

INDEX = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'self'; script-src 'self'; connect-src 'self' ws://127.0.0.1:* ws://localhost:*">
  <title>Updates E2E</title>
  <script src="neutralino.js"></script>
</head>
<body>
  <main><h1>Updates E2E</h1></main>
  <script type="module" src="main.js"></script>
</body>
</html>
"""

MAIN_JS = """import { PythonBackend } from './python-bridge.mjs';

Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
backend.ready().then(() => backend.invoke('page_ready', { title: document.title }));
"""


def app_toml(version: str, manifest_url: str) -> str:
    return f"""[app]
id = "{APP_ID}"
name = "Updates E2E"
version = "{version}"
entry = "app.py"

[updates]
enabled = true
provider = "url"
url = "{manifest_url}"
check_on_startup = true
check_interval_hours = 0
activation = "next-start"
keep_versions = 2
"""


def make_project(dest: Path, version: str, manifest_url: str, behaviour: str = "good") -> Path:
    if dest.exists():
        shutil.rmtree(dest)
    fe = dest / "frontend"
    fe.mkdir(parents=True)
    (dest / "app.toml").write_text(app_toml(version, manifest_url))
    (dest / "app.py").write_text(APP_PY.replace("@BEHAVIOUR@", behaviour))
    (fe / "index.html").write_text(INDEX)
    (fe / "main.js").write_text(MAIN_JS)
    for name in ("neutralino.js", "python-bridge.mjs"):
        shutil.copy2(BRIDGE / name, fe / name)
    return dest


def make_uv_project(dest: Path, version: str, manifest_url: str, behaviour: str = "good") -> Path:
    """The same app in the ``init --uv`` layout (spec 23 D1/D2): the version
    is only in ``pyproject.toml``; the code is in the package ``upde2e``,
    started through the ``app.py`` shim; ``app.toml`` is found above it."""
    make_project(dest, version, manifest_url, behaviour)
    toml = app_toml(version, manifest_url).replace(f'version = "{version}"\n', "", 1)
    (dest / "app.toml").write_text(toml)
    (dest / "pyproject.toml").write_text(
        f'[project]\nname = "upde2e"\nversion = "{version}"\nrequires-python = ">=3.11"\n'
    )
    pkg = dest / "upde2e"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    code = (dest / "app.py").read_text()
    code = code.replace(
        "HERE = Path(__file__).resolve().parent", "HERE = Path(__file__).resolve().parent.parent"
    )
    code = code.replace('resources="frontend"', 'resources=HERE / "frontend"')
    code = code.replace('if __name__ == "__main__":\n    app.run()', "def main():\n    app.run()")
    assert "def main():" in code and 'HERE / "frontend"' in code
    (pkg / "app.py").write_text(code)
    (dest / "app.py").write_text(
        'from upde2e.app import main\n\nif __name__ == "__main__":\n    main()\n'
    )
    return dest


# --------------------------------------------------------------- managed + NumPy
MANAGED_APP_ID = "org.neutralinopython.managedupdatese2e"

MANAGED_APP_PY = '''"""Managed update E2E app: NumPy from the version's own venv, shown on the page."""

import json
import os
import sys
from pathlib import Path

import numpy

from neutralino import Application
from neutralino.updates import UpdateManager, load_config, start_background_checks

HERE = Path(__file__).resolve().parent
BEHAVIOUR = "@BEHAVIOUR@"
config = load_config(HERE / "app.toml")
status_dir = Path(os.environ["UPDATES_E2E_STATUS"])
if BEHAVIOUR == "broken":
    (status_dir / f"broken-{config.app.version}-{os.getpid()}").write_text(numpy.__file__)
    sys.exit(3)

VALUE = int(numpy.arange(1, 11).prod() // numpy.int64(1000))  # 10! // 1000 = 3628
updates = UpdateManager(config)
app = Application(resources="frontend", title="Managed Updates E2E", width=400, height=300)
record = {
    "version": config.app.version,
    "root": os.environ.get("NEUTRALINO_UPDATE_ROOT"),
    "numpy": numpy.__version__,
    "numpy_file": numpy.__file__,
    "prefix": sys.prefix,
}


def finish(result):
    record["check"] = result.status.value
    record["latest"] = result.latest_version
    record["error"] = str(result.error) if result.error else None
    record["pending_restart"] = updates.pending_restart
    out = status_dir / f"run-{config.app.version}-{os.getpid()}.json"
    out.write_text(json.dumps(record))
    app.request_stop()


@app.expose()
def numpy_value() -> int:
    return VALUE


@app.expose()
def page_ready(title: str, shown: str) -> bool:
    record["page_title"] = title
    record["shown"] = shown
    record["confirmed"] = updates.confirm_healthy()
    start_background_checks(app, updates, initial_delay=0, interval=0, on_result=finish)
    return True


if __name__ == "__main__":
    app.run()
    # the user's explicit "restart now" (here: the test's switch), never automatic
    if os.environ.get("UPDATES_E2E_RELAUNCH") == "1" and updates.pending_restart:
        updates.relaunch([])
'''

MANAGED_MAIN_JS = """import { PythonBackend } from './python-bridge.mjs';

Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
backend.ready().then(async () => {
  const value = await backend.invoke('numpy_value', {});
  const heading = document.querySelector('h1');
  heading.textContent = 'numpy says ' + value;
  await backend.invoke('page_ready', { title: document.title, shown: heading.textContent });
});
"""


def make_managed_project(
    dest: Path, version: str, manifest_url: str, requirements: str, behaviour: str = "good"
) -> Path:
    """The E2E project with a pinned (hashed) compiled dependency (NumPy)."""
    make_project(dest, version, manifest_url, behaviour)
    toml = (dest / "app.toml").read_text()
    (dest / "app.toml").write_text(
        toml.replace(f'id = "{APP_ID}"', f'id = "{MANAGED_APP_ID}"').replace(
            'name = "Updates E2E"', 'name = "Managed Updates E2E"'
        )
    )
    (dest / "app.py").write_text(MANAGED_APP_PY.replace("@BEHAVIOUR@", behaviour))
    (dest / "frontend" / "main.js").write_text(MANAGED_MAIN_JS)
    index = (dest / "frontend" / "index.html").read_text()
    (dest / "frontend" / "index.html").write_text(
        index.replace("<title>Updates E2E</title>", "<title>Managed Updates E2E</title>")
    )
    (dest / "requirements.txt").write_text(requirements)
    return dest
