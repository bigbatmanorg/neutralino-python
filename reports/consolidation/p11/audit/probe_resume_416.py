"""P11 probe: a complete staging/<sha>.tar.gz.part (interrupted after the last byte,
before the rename) makes every later download ask for `Range: bytes=<size>-`; a
RFC 7233 server (GitHub's asset host, S3, nginx) answers 416 and the update never
stages again."""
import sys, tempfile
from pathlib import Path
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[4]))
from tests.support.release_server import FakeServer
from tests.unit.updates.conftest import config_for, install_version, release_archive, manifest_doc, PLATFORM
from neutralino.updates import InstallPaths, UpdateManager
from neutralino.updates._layout import Layout, set_initial

tmp = Path(tempfile.mkdtemp(dir="/tmp/claude-1000/s/456361273833/scratchpad/audit"))
root = tmp / "root"
install_version(root, "1.0.0"); set_initial(Layout(root), "1.0.0")
archive = release_archive("1.1.0")
doc = manifest_doc("1.1.0", archive)
asset = doc["assets"][PLATFORM]
with FakeServer("rel") as s:
    def rfc7233(h):  # what real static hosts do
        rng = h.headers.get("Range")
        if rng:
            start = int(rng[6:-1])
            if start >= len(archive):
                h.send(416, b"", {"Content-Range": f"bytes */{len(archive)}"}); return
            h.send(206, archive[start:], {"Content-Range": f"bytes {start}-{len(archive)-1}/{len(archive)}"}); return
        h.send(200, archive)
    s.handle(f"/rel/{asset['name']}", rfc7233)
    s.add("/rel/manifest.json", doc)
    m = UpdateManager(config_for(f"{s.url}/rel/manifest.json"), InstallPaths(root, tmp / "cache"), platform=PLATFORM, env={})
    staging = root / "staging"; staging.mkdir(exist_ok=True)
    (staging / f"{asset['sha256']}.tar.gz.part").write_bytes(archive)  # crash after fsync, before replace
    for attempt in range(3):
        r = m.check_quietly()
        try:
            r = m.download_and_stage(r)
            print("attempt", attempt, r.status)
        except Exception as e:
            print("attempt", attempt, type(e).__name__, e)
