"""F00-04 prototype: add per-ABI compiled payloads to a real portable build.

python -I make_portable_abi.py BUILD ABI_SRC
  BUILD    output of `neutralino build` (portable)
  ABI_SRC  folder with one subfolder per ABI tag (cp311-win_amd64, cp313-win_amd64),
           each made by `uv pip install --target ... --python-platform ...
           --python-version X.Y --only-binary :all:`

Copies the terminal probe into BUILD/app/, the payloads into BUILD/vendor-abi/,
points manifest.json at the probe and writes BUILD/boot_abi.py: the generated
boot.py plus one step that puts vendor-abi/<this interpreter's tag> on sys.path,
or stops with the list of tags the build carries. Prototype of the payload
strategy only; the build command itself still refuses compiled extensions.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD, ABI_SRC = Path(sys.argv[1]), Path(sys.argv[2])

STEP = """
    import sysconfig

    tag = "cp%d%d-%s" % (
        sys.version_info[0],
        sys.version_info[1],
        sysconfig.get_platform().replace("-", "_").replace(".", "_"),
    )
    abi_root = os.path.join(here, "vendor-abi")
    if os.path.isdir(abi_root):
        if not os.path.isdir(os.path.join(abi_root, tag)):
            _fail(
                "this build has compiled parts for %s, not for this Python (%s); "
                "start it with one of those Python versions"
                % (", ".join(sorted(os.listdir(abi_root))), tag)
            )
        sys.path.insert(0, os.path.join(abi_root, tag))
"""

boot = (BUILD / "boot.py").read_text("utf-8")
anchor = (
    '    sys.path[:0] = [os.path.join(here, "vendor"), os.path.dirname(os.path.abspath(rel))]\n'
)
assert boot.count(anchor) == 1, "boot.py changed; update the prototype anchor"
(BUILD / "boot_abi.py").write_text(boot.replace(anchor, anchor + STEP), "utf-8")

app = BUILD / "app"
for name in ("term_app_win.py", "winpty_session.py", "fixtures.py"):
    shutil.copy2(HERE / name, app / name)
shutil.copy2(HERE.parent / "osinput.py", app / "osinput.py")  # found through app/ on sys.path
shutil.copytree(ABI_SRC, BUILD / "vendor-abi", dirs_exist_ok=True)

manifest = json.loads((BUILD / "manifest.json").read_text("utf-8"))
manifest["entry"] = "term_app_win.py"
(BUILD / "manifest.json").write_text(json.dumps(manifest, indent=2), "utf-8")
print("tags:", sorted(p.name for p in (BUILD / "vendor-abi").iterdir()))
