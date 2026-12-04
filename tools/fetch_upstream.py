"""Recreate the git-ignored .upstream/ directory from contracts/upstream-lock.json.

Clones both upstream repositories at the pinned commits, downloads the core
archive and client assets, and verifies every SHA-256 before extracting.

Run: uv run python tools/fetch_upstream.py [--no-source]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOCK = json.loads((REPO / "contracts" / "upstream-lock.json").read_text(encoding="utf-8"))
UP = REPO / ".upstream"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dest: Path, expected: str) -> None:
    if dest.exists() and sha256(dest) == expected:
        return
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=60) as r, tmp.open("wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    got = sha256(tmp)
    if got != expected:
        tmp.unlink()
        raise SystemExit(f"hash mismatch for {url}: {got} != {expected}")
    tmp.replace(dest)


def clone(repo: str, commit: str, dest: Path) -> None:
    if not dest.exists():
        subprocess.run(["git", "clone", "-q", "--filter=blob:none", repo, str(dest)], check=True)
    subprocess.run(["git", "-C", str(dest), "checkout", "-q", commit], check=True)
    head = subprocess.run(
        ["git", "-C", str(dest), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    if head != commit:
        raise SystemExit(f"{dest}: HEAD {head} != pinned {commit}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-source", action="store_true", help="skip git clones")
    args = ap.parse_args()
    (UP / "dl").mkdir(parents=True, exist_ok=True)
    core = LOCK["core"]
    archive = UP / "dl" / core["archive"]["name"]
    download(core["archive"]["url"], archive, core["archive"]["sha256"])
    bindir = UP / "core-bin"
    bindir.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for name, meta in core["binaries"].items():
            target = bindir / name
            if not (target.exists() and sha256(target) == meta["sha256"]):
                target.write_bytes(z.read(name))
            if sha256(target) != meta["sha256"]:
                raise SystemExit(f"binary hash mismatch: {name}")
            target.chmod(0o755)
    client = LOCK["client"]
    base = f"{client['repository']}/releases/download/{client['tag']}"
    for name, meta in client["assets"].items():
        download(f"{base}/{name}", UP / "dl" / name, meta["sha256"])
    if not args.no_source:
        clone(core["repository"] + ".git", core["commit"], UP / "core")
        clone(client["repository"] + ".git", client["commit"], UP / "client")
    print("upstream verified")
    return 0


if __name__ == "__main__":
    sys.exit(main())
