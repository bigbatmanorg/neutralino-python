"""Release helper of the updater demo: build releases, publish one, serve them on loopback.

    python demo.py release VERSION [--broken] [--url URL] [--wheelhouse DIR]
    python demo.py publish VERSION
    python demo.py serve [--port 8765]

``release`` copies app.py, app.toml and requirements.txt into ``releases/src-VERSION/``
with that version (and, with ``--url``, another manifest URL), then runs
``neutralino release --mode managed`` with the wheels of ``wheelhouse/`` (offline) into
``releases/VERSION/``. ``--broken`` adds the ``BROKEN`` marker that makes the release exit
before its window opens. ``publish`` copies one release into ``releases/site/``, the folder
``serve`` answers from (127.0.0.1 only; plain http is accepted by the updater for loopback
hosts only). Nothing here talks to any other host.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import http.server
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RELEASES = HERE / "releases"
SITE = RELEASES / "site"
SOURCES = ("app.py", "app.toml", "requirements.txt")
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")


def release(version: str, *, broken: bool, url: str | None, wheelhouse: Path) -> Path:
    if not VERSION_RE.fullmatch(version):
        raise SystemExit(f"not a release version: {version!r} (use MAJOR.MINOR.PATCH)")
    if not any(wheelhouse.glob("*.whl")):
        raise SystemExit(f"no wheels in {wheelhouse}: download them first (see README.md)")
    src = RELEASES / f"src-{version}"
    out = RELEASES / version
    for d in (src, out):
        shutil.rmtree(d, ignore_errors=True)
    src.mkdir(parents=True)
    for name in SOURCES:
        shutil.copy2(HERE / name, src / name)
    toml = (src / "app.toml").read_text("utf-8")
    toml = re.sub(r'(?m)^version = "[^"]*"', f'version = "{version}"', toml, count=1)
    if url is not None:
        toml = re.sub(r'(?m)^url = "[^"]*"', f'url = "{url}"', toml, count=1)
    (src / "app.toml").write_text(toml, "utf-8")
    if broken:
        (src / "BROKEN").write_text("this release exits before its window opens\n", "utf-8")
    neutralino = shutil.which("neutralino")
    if neutralino is None:
        raise SystemExit("the neutralino command is not on PATH (pip install neutralino-python)")
    cmd = [neutralino, "release", "--project", str(src), "--out", str(out), "--mode", "managed",
           "--wheelhouse", str(wheelhouse), "--python-version", "3.12"]  # fmt: skip
    if subprocess.run(cmd, check=False).returncode != 0:
        raise SystemExit(f"neutralino release failed for {version}")
    print(f"built {version}{' (broken)' if broken else ''} in {out}")
    return out


def publish(version: str) -> None:
    out = RELEASES / version
    if not (out / "manifest.json").is_file():
        raise SystemExit(f"no release {version}: run 'python demo.py release {version}' first")
    SITE.mkdir(parents=True, exist_ok=True)
    for f in out.iterdir():
        if f.is_file():
            shutil.copy2(f, SITE / f.name)
    print(f"published {version}: {SITE / 'manifest.json'} now names {version}")


def serve(port: int) -> None:
    SITE.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(SITE))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"serving {SITE} at http://127.0.0.1:{httpd.server_address[1]}/", flush=True)
        with contextlib.suppress(KeyboardInterrupt):
            httpd.serve_forever()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    r = sub.add_parser("release", help="build releases/VERSION with neutralino release")
    r.add_argument("version")
    r.add_argument("--broken", action="store_true", help="a release that exits at start")
    r.add_argument("--url", help="manifest URL baked into the release (default: app.toml's)")
    r.add_argument("--wheelhouse", type=Path, default=HERE / "wheelhouse")
    p = sub.add_parser("publish", help="make releases/VERSION the one the server offers")
    p.add_argument("version")
    s = sub.add_parser("serve", help="serve releases/site on 127.0.0.1")
    s.add_argument("--port", type=int, default=8765, help="0: any free port (printed)")
    a = ap.parse_args(argv)
    if a.command == "release":
        release(a.version, broken=a.broken, url=a.url, wheelhouse=a.wheelhouse.resolve())
    elif a.command == "publish":
        publish(a.version)
    else:
        serve(a.port)


if __name__ == "__main__":
    sys.exit(main())
