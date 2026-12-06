"""Canonical clean-checkout build of the release artifacts (wheel + sdist).

The only supported way to produce ``dist/``; CI runs exactly this. From a fresh
clone or source archive it:

1. checks Node against ``package.json`` ``engines`` (pinned in ``.nvmrc``);
2. ``npm ci`` (exact lockfile install; ``--no-npm-ci`` reuses node_modules);
3. prepares generated files: the bridge copies (``sync_bridge.py``), the emoji
   allowlist (``emoji_data.py``) and the renderer (``build_assets.py``), then
   runs each generator's ``--check``;
4. ``uv build`` into an empty output folder (sdist first, then the wheel is
   built *from the sdist*, which proves the sdist needs no Node);
5. verifies both artifacts: every file below ``src/neutralino`` (renderer,
   skills, examples, templates, docs, bridge) is present byte-for-byte, no
   unexpected file is packed, and the renderer manifest hashes match;
6. writes ``SHA256SUMS``.

Any failure exits non-zero and leaves no artifacts in the output folder.
The script and the tools it runs use only the standard library, so it runs
before the project is installed: in a clean checkout run it first, then
``uv sync --locked``.
``pyproject.toml`` also lists the renderer licence texts in
``license-files``, so a bare ``uv build`` without step 3 fails instead of
producing a wheel without the renderer.

    uv run --no-project python tools/build_dist.py [--out dist] [--no-npm-ci] [--prepare-only]
    uv run --no-project python tools/build_dist.py --verify-only [--out dist]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PKG = REPO / "src" / "neutralino"
SKIP_PARTS = {"__pycache__"}
SDIST_ROOT_FILES = {"pyproject.toml", "README.md", "LICENSE", "THIRD_PARTY_NOTICES.md", "PKG-INFO"}
# Content groups the release must carry (prefix below the package -> label).
REQUIRED_GROUPS = {
    "_data/renderer/": "renderer",
    "_data/designer/": "designer",
    "_data/skills/": "skills",
    "_data/examples/": "examples",
    "templates/": "templates",
    "_data/docs/": "documentation",
    "_data/explorer/": "explorer",
    "frontend/": "page bridge",
}


class BuildError(Exception):
    pass


def run(cmd: list[str], **kw: object) -> None:
    print("+", " ".join(cmd), flush=True)
    # Resolve through PATH/PATHEXT: on Windows npm is npm.cmd, which
    # CreateProcess does not find from the bare name.
    exe = shutil.which(cmd[0])
    if exe is None:
        raise BuildError(f"{cmd[0]} not found on PATH")
    cmd = [exe, *cmd[1:]]
    r = subprocess.run(cmd, cwd=REPO, check=False, **kw)  # type: ignore[call-overload]
    if r.returncode != 0:
        raise BuildError(f"command failed ({r.returncode}): {' '.join(cmd)}")


# ------------------------------------------------------------------- node
def _version(text: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text.strip())
    if not m:
        raise BuildError(f"unparseable version {text!r}")
    return int(m[1]), int(m[2]), int(m[3])


def node_satisfies(version: str, spec: str) -> bool:
    """``spec`` is ``||``-joined ``^X.Y.Z`` / ``>=X.Y.Z`` terms (the form npm packages use)."""
    v = _version(version)
    for term in spec.split("||"):
        term = term.strip()
        if term.startswith(">="):
            if v >= _version(term[2:]):
                return True
        elif term.startswith("^"):
            lo = _version(term[1:])
            if v[0] == lo[0] and v >= lo:
                return True
        else:
            raise BuildError(f"unsupported engines term {term!r}")
    return False


def check_node() -> None:
    spec = json.loads((REPO / "package.json").read_text("utf-8"))["engines"]["node"]
    pinned = (REPO / ".nvmrc").read_text("utf-8").strip()
    if not node_satisfies(pinned, spec):
        raise BuildError(f".nvmrc {pinned} does not satisfy engines.node {spec!r}")
    try:
        out = subprocess.run(["node", "--version"], capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError) as e:
        raise BuildError(f"node not found (install Node {pinned}, see .nvmrc): {e}") from e
    have = out.stdout.strip()
    if not node_satisfies(have, spec):
        raise BuildError(f"node {have} does not satisfy engines.node {spec!r} (use {pinned})")
    print(f"node {have} (engines {spec}, pinned {pinned})")


# ---------------------------------------------------------------- prepare
def prepare(npm_ci: bool) -> None:
    check_node()
    if npm_ci:
        run(["npm", "ci", "--no-audit", "--no-fund"])
    elif not (REPO / "node_modules").is_dir():
        raise BuildError("node_modules missing: run without --no-npm-ci")
    py = [sys.executable]
    run([*py, "tools/sync_bridge.py"])
    run([*py, "tools/emoji_data.py"])
    run([*py, "tools/build_assets.py"])
    check_generated()


def check_generated() -> None:
    """The generated files are current (each generator's --check); nothing written."""
    py = [sys.executable]
    for tool in ("sync_bridge.py", "emoji_data.py", "build_assets.py"):
        run([*py, f"tools/{tool}", "--check"])


# ----------------------------------------------------------------- verify
def expected_files() -> dict[str, bytes]:
    """Package-relative POSIX path -> bytes of everything the release must contain."""
    out: dict[str, bytes] = {}
    for p in sorted(PKG.rglob("*")):
        if p.is_file() and not SKIP_PARTS & set(p.parts) and p.suffix != ".pyc":
            out[p.relative_to(PKG).as_posix()] = p.read_bytes()
    return out


def _compare(kind: str, got: dict[str, bytes], want: dict[str, bytes]) -> list[str]:
    errors: list[str] = []
    for rel in sorted(want.keys() - got.keys()):
        errors.append(f"{kind}: missing neutralino/{rel}")
    for rel in sorted(got.keys() - want.keys()):
        errors.append(f"{kind}: unexpected neutralino/{rel}")
    for rel in sorted(want.keys() & got.keys()):
        if got[rel] != want[rel]:
            errors.append(f"{kind}: differs from the source tree: neutralino/{rel}")
    return errors


def check_renderer(kind: str, files: dict[str, bytes]) -> list[str]:
    """The staged renderer and Designer builds match their manifests."""
    errors: list[str] = []
    for target in ("renderer", "designer"):
        raw = files.get(f"_data/{target}/manifest.json")
        if raw is None:
            errors.append(f"{kind}: {target} manifest missing (run tools/build_assets.py)")
            continue
        for rel, sha in json.loads(raw)["files"].items():
            data = files.get(f"_data/{target}/{rel}")
            if data is None or hashlib.sha256(data).hexdigest() != sha:
                errors.append(f"{kind}: {target} file missing or modified: {rel}")
    return errors


def groups(files: dict[str, bytes]) -> dict[str, int]:
    return {
        label: sum(1 for r in files if r.startswith(prefix))
        for prefix, label in REQUIRED_GROUPS.items()
    }


def read_wheel(path: Path) -> tuple[dict[str, bytes], list[str]]:
    files: dict[str, bytes] = {}
    other: list[str] = []
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if name.endswith("/"):
                continue
            if name.startswith("neutralino/"):
                files[name.removeprefix("neutralino/")] = z.read(name)
            else:
                other.append(name)
    return files, other


def read_sdist(path: Path) -> tuple[dict[str, bytes], list[str]]:
    files: dict[str, bytes] = {}
    other: list[str] = []
    with tarfile.open(path) as t:
        for m in t.getmembers():
            if not m.isfile():
                continue
            top, _, rest = m.name.partition("/")
            if not top:
                raise BuildError(f"sdist member without a top folder: {m.name}")
            f = t.extractfile(m)
            assert f is not None
            data = f.read()
            if rest.startswith("src/neutralino/"):
                files[rest.removeprefix("src/neutralino/")] = data
            else:
                other.append(rest)
    return files, other


def verify(out: Path) -> list[str]:
    wheels = sorted(out.glob("*.whl"))
    sdists = sorted(out.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        return [f"expected one wheel and one sdist in {out}, found {wheels + sdists}"]
    want = expected_files()
    errors: list[str] = []
    if "_data/renderer/manifest.json" not in want:
        errors.append("source tree has no staged renderer (run tools/build_assets.py)")
    wf, wother = read_wheel(wheels[0])
    errors += _compare("wheel", wf, want) + check_renderer("wheel", wf)
    for name in wother:
        if not re.match(r"neutralino_python-[^/]+\.dist-info/", name):
            errors.append(f"wheel: file outside the package: {name}")
    if not any(
        n.endswith("licenses/src/neutralino/_data/renderer/LICENSES/packages.json") for n in wother
    ):
        errors.append("wheel: renderer licence manifest not in dist-info/licenses")
    sf, sother = read_sdist(sdists[0])
    errors += _compare("sdist", sf, want) + check_renderer("sdist", sf)
    for name in sother:
        if name not in SDIST_ROOT_FILES and name != "pyproject.toml.orig":
            errors.append(f"sdist: unexpected file outside src/neutralino: {name}")
    for name in SDIST_ROOT_FILES - set(sother):
        errors.append(f"sdist: missing {name}")
    for kind, files in (("wheel", wf), ("sdist", sf)):
        for label, n in groups(files).items():
            if n == 0:
                errors.append(f"{kind}: no {label} files")
    if not errors:
        for kind, files in (("wheel", wf), ("sdist", sf)):
            print(
                f"{kind}: {len(files)} package files, "
                + ", ".join(f"{label} {n}" for label, n in groups(files).items())
            )
    return errors


def write_sums(out: Path) -> None:
    lines = [
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
        for p in sorted([*out.glob("*.whl"), *out.glob("*.tar.gz")])
    ]
    (out / "SHA256SUMS").write_text("".join(lines), encoding="utf-8", newline="\n")
    sys.stdout.write("".join(lines))


# ------------------------------------------------------------------- main
BUILD_OUTPUTS = ("*.whl", "*.tar.gz", "SHA256SUMS", ".gitignore")  # uv writes .gitignore


def clear_out(out: Path) -> None:
    """Remove earlier build outputs from ``out``; refuse (and delete nothing)
    when it holds anything else, so a wrong --out never wipes a folder."""
    if not out.exists():
        return
    if not out.is_dir():
        raise BuildError(f"--out {out} is not a folder")
    other = sorted(
        p.name
        for p in out.iterdir()
        if not (p.is_file() and any(p.match(g) for g in BUILD_OUTPUTS))
    )
    if other:
        raise BuildError(
            f"--out {out} holds other files ({', '.join(other[:5])}); use an empty folder"
        )
    for p in out.iterdir():
        p.unlink()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Canonical release build: prepare, build, verify.")
    ap.add_argument("--out", type=Path, default=REPO / "dist")
    ap.add_argument("--no-npm-ci", action="store_true", help="reuse the existing node_modules")
    ap.add_argument("--prepare-only", action="store_true", help="prepare generated files only")
    ap.add_argument("--verify-only", action="store_true", help="verify artifacts in --out")
    ap.add_argument(
        "--no-prepare",
        action="store_true",
        help="check the generated files instead of regenerating them (writes nothing in the tree)",
    )
    a = ap.parse_args(argv)
    if a.no_prepare and a.prepare_only:
        ap.error("--no-prepare and --prepare-only exclude each other")
    out: Path = a.out.resolve()
    try:
        if a.verify_only:
            errors = verify(out)
        else:
            if a.no_prepare:
                check_generated()
            else:
                prepare(npm_ci=not a.no_npm_ci)
            if a.prepare_only:
                return 0
            clear_out(out)
            run(["uv", "build", "--out-dir", str(out)])
            errors = verify(out)
            if errors:
                clear_out(out)
    except BuildError as e:
        print(f"build_dist: {e}", file=sys.stderr)
        return 1
    if errors:
        for e in errors[:50]:
            print(e, file=sys.stderr)
        print(f"build_dist: {len(errors)} problem(s); artifacts rejected", file=sys.stderr)
        return 1
    write_sums(out)
    print(f"build_dist: OK -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
