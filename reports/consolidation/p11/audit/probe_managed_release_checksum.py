"""P11 probe: build_release(mode='managed') rewrites app/app.toml after checksums.txt was written.

With an app.toml whose version line is valid TOML but not byte-identical to
`version = "X"\n` (single quotes here), the bundled install.py's checksum check fails."""
import hashlib, io, json, shutil, sys, tarfile, tempfile
from pathlib import Path
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[4]))
from tests.support import native
from tests.support.update_apps import make_project
from neutralino.updates.release import build_release

tmp = Path(tempfile.mkdtemp(prefix="p11-", dir="/tmp/claude-1000/s/456361273833/scratchpad/audit"))
rt = native.binary_path()
dest = tmp / "rt" ; dest.mkdir(); shutil.copy(rt, dest / rt.name); (dest / rt.name).chmod(0o755)
project = make_project(tmp / "proj", "1.0.0", "https://example.test/rel/manifest.json")
toml = (project / "app.toml").read_text()
toml = toml.replace('version = "1.0.0"', "version = '1.0.0'")
(project / "app.toml").write_text(toml)
r = build_release(project, tmp / "out", runtime_path=dest / rt.name, mode="managed")
with tarfile.open(r.archive) as tar:
    sums = dict(l.split("  ")[::-1] for l in tar.extractfile("checksums.txt").read().decode().splitlines())
    data = tar.extractfile("app/app.toml").read()
print("listed  app/app.toml:", sums.get("app/app.toml"))
print("actual  app/app.toml:", hashlib.sha256(data).hexdigest())
print("match:", sums.get("app/app.toml") == hashlib.sha256(data).hexdigest())
# run the bundled installer's checksum verification exactly as install.sh would
x = tmp / "x"; x.mkdir()
with tarfile.open(r.archive) as tar:
    tar.extractall(x, filter="data")
import subprocess, os
env = {"HOME": str(tmp / "home"), "PATH": "/usr/bin:/bin"}
p = subprocess.run([sys.executable, "-I", str(x / "install.py"), "--no-desktop"], env=env, capture_output=True, text=True, timeout=600)
print("install.py exit", p.returncode, (p.stderr or p.stdout).strip()[-300:])
shutil.rmtree(tmp)
