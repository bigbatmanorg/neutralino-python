"""Build the renderer and the Designer and stage them as package data with an
integrity manifest each.

    uv run python tools/build_assets.py          # build:renderer + build:designer, stage both
    uv run python tools/build_assets.py --check  # fail if staged assets are missing/stale
    uv run python tools/build_assets.py --out DIR  # stage the renderer into DIR (reproducibility)
    uv run python tools/build_assets.py --target designer [--out DIR] [--check]

The Designer (``_data/designer``, F03) is a second compiled entry over the same
renderer sources: a custom frontend for ``neutralino designer``, with its own
manifest and licence files, no import map and no shared modules.

Output: src/neutralino/_data/renderer/{index.html, assets/*, neutralino.js,
shared/*.mjs, LICENSES/*, manifest.json}. ``manifest.json`` records the SHA-256
of every file, the source digest the build came from (renderer sources,
contracts, bridge, npm lock, licence supplements) and the build id the
renderer reports in its hello.

Licences: the Vite config's ``neutralino-bundled-packages`` plugin lists every
npm package whose code or CSS is in an emitted chunk (from the bundler's module
graph). Each package's declared licence must be in ``ALLOWED`` (SPDX
expressions: one allowed alternative of an ``OR``, all parts of an ``AND``) and
its licence text is installed under ``LICENSES/<package>@<version>/``;
``LICENSES/packages.json`` is the licence manifest. A package without a
licence file needs a reviewed, version-pinned entry in
``tools/licences/supplements.json``. Anything else fails the build.
Node/npm are maintainer-only: applications never need them.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BUILD = REPO / "build" / "renderer"
DEST = REPO / "src" / "neutralino" / "_data" / "renderer"
CLIENT = REPO / "src" / "neutralino" / "templates" / "default" / "frontend" / "neutralino.js"
SOURCES = [
    REPO / "renderer",
    REPO / "src" / "neutralino" / "frontend" / "python-bridge.mjs",
    REPO / "package-lock.json",
    REPO / "vite.renderer.config.ts",
    REPO / "tools" / "build_assets.py",
    REPO / "tools" / "licences",
]
DESIGNER_SOURCES = [
    *SOURCES,
    REPO / "designer",
    REPO / "vite.designer.config.ts",
]
# name -> (npm script, default vite output, default staging dir, sources)
TARGETS: dict[str, tuple[str, Path, Path, list[Path]]] = {
    "renderer": ("build:renderer", BUILD, DEST, SOURCES),
    "designer": (
        "build:designer",
        REPO / "build" / "designer",
        REPO / "src" / "neutralino" / "_data" / "designer",
        DESIGNER_SOURCES,
    ),
}
LICENCES = REPO / "tools" / "licences"
UPSTREAM_LOCK = REPO / "src" / "neutralino" / "_data" / "upstream-lock.json"
CLIENT_LICENSE = REPO / "src" / "neutralino" / "_data" / "LICENSE.neutralino-js-client"
# Licences accepted without asking the owner (permissive, notice-only).
ALLOWED = frozenset({"MIT", "ISC", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "0BSD"})
_LICENCE_FILE = re.compile(r"(?i)^(licen[cs]e|copying|notice)([.-].*)?$")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_digest(target: str = "renderer") -> str:
    h = hashlib.sha256()
    files: list[Path] = []
    for s in TARGETS[target][3]:
        if s.is_dir():
            files += [p for p in s.rglob("*") if p.is_file() and "node_modules" not in p.parts]
        else:
            files.append(s)
    for p in sorted(files, key=lambda p: p.parts):  # WindowsPath sorts case-insensitively
        rel = p.relative_to(REPO).as_posix()
        h.update(rel.encode() + b"\0" + sha256(p).encode() + b"\n")
    return h.hexdigest()


# Bare specifiers an application's compiled React module may import: they
# resolve (through the page import map) to shims re-exporting the renderer's
# own instances, so hooks, context and the Mantine provider are shared.
SHARED = {
    "react": ("react.mjs", "React", True),
    "react/jsx-runtime": ("react-jsx-runtime.mjs", "JsxRuntime", False),
    "react-dom": ("react-dom.mjs", "ReactDOM", True),
    "react-dom/client": ("react-dom-client.mjs", "ReactDOMClient", False),
    "@mantine/core": ("mantine-core.mjs", "Mantine", False),
    "@mantine/hooks": ("mantine-hooks.mjs", "MantineHooks", False),
}


def export_names(spec: str) -> list[str]:
    node = shutil.which("node")
    assert node is not None
    out = subprocess.run(
        [
            node,
            "--input-type=module",
            "-e",
            f"const m = await import({json.dumps(spec)}); console.log(JSON.stringify(Object.keys(m)))",
        ],
        cwd=REPO,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return sorted(k for k in json.loads(out) if k != "default" and k.isidentifier())


def write_shared(dest: Path) -> dict[str, str]:
    (dest / "shared").mkdir(exist_ok=True)
    imports: dict[str, str] = {}
    for spec, (fname, key, has_default) in SHARED.items():
        names = export_names(spec)
        lines = [
            f"// Shared {spec} of the neutralino-python renderer (generated).",
            "const g = globalThis.NeutralinoUI;",
            "if (!g) throw new Error('neutralino-python renderer is not loaded');",
            f"const m = g.{key};",
        ]
        if has_default:
            lines.append("export default m.default ?? m;")
        lines.append("export const { " + ", ".join(names) + " } = m;")
        (dest / "shared" / fname).write_text(
            "\n".join(lines) + "\n", encoding="utf-8", newline="\n"
        )
        imports[spec] = f"./shared/{fname}"
    return imports


def inject_importmap(index: Path, imports: dict[str, str]) -> None:
    html = index.read_text(encoding="utf-8")
    body = json.dumps({"imports": imports}, sort_keys=True)
    digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
    tag = f'<script type="importmap">{body}</script>'
    marker = '<script src="neutralino.js"></script>'
    assert marker in html, "index.html lost the neutralino.js script tag"
    html = html.replace(marker, tag + "\n  " + marker, 1)
    assert "script-src 'self';" in html, "unexpected CSP in index.html"
    html = html.replace("script-src 'self';", f"script-src 'self' 'sha256-{digest}';", 1)
    index.write_text(html, encoding="utf-8", newline="\n")


class LicenceError(Exception):
    pass


def spdx_allowed(expr: str) -> bool:
    """True if the SPDX expression can be satisfied with ALLOWED licences."""
    tokens = re.findall(r"\(|\)|[A-Za-z0-9.+-]+", expr)
    pos = 0

    def atom() -> bool:
        nonlocal pos
        if pos >= len(tokens):
            raise LicenceError(f"bad SPDX expression {expr!r}")
        t = tokens[pos]
        pos += 1
        if t == "(":
            v = disj()
            if pos >= len(tokens) or tokens[pos] != ")":
                raise LicenceError(f"bad SPDX expression {expr!r}")
            pos += 1
            return v
        if t in ("AND", "OR", "WITH", ")"):
            raise LicenceError(f"bad SPDX expression {expr!r}")
        if pos < len(tokens) and tokens[pos] == "WITH":
            pos += 2  # an exception clause is not on the allow list
            return False
        return t in ALLOWED

    def conj() -> bool:
        nonlocal pos
        v = atom()
        while pos < len(tokens) and tokens[pos] == "AND":
            pos += 1
            v = atom() and v
        return v

    def disj() -> bool:
        nonlocal pos
        v = conj()
        while pos < len(tokens) and tokens[pos] == "OR":
            pos += 1
            v = conj() or v
        return v

    result = disj()
    if pos != len(tokens):
        raise LicenceError(f"bad SPDX expression {expr!r}")
    return result


def _declared(pkg: dict[str, object]) -> str:
    lic = pkg.get("license")
    if isinstance(lic, dict):
        lic = lic.get("type")  # pyright: ignore[reportUnknownMemberType]
    if lic is None and isinstance(pkg.get("licenses"), list):
        types = [str(x.get("type")) for x in pkg["licenses"] if isinstance(x, dict)]  # type: ignore[union-attr]
        lic = " OR ".join(types) if types else None
    return str(lic) if lic else ""


def install_licences(build_dir: Path, dest: Path) -> list[dict[str, object]]:
    """Write LICENSES/ for every bundled package; raise LicenceError on problems."""
    graph = json.loads((build_dir / "bundle-packages.json").read_text(encoding="utf-8"))
    supplements = json.loads((LICENCES / "supplements.json").read_text(encoding="utf-8"))[
        "packages"
    ]
    problems: list[str] = [f"unattributed bundled module {u}" for u in graph["unknown"]]
    out = dest / "LICENSES"
    out.mkdir(parents=True)
    entries: list[dict[str, object]] = []
    used_supplements: set[str] = set()
    for item in graph["packages"]:
        root = REPO / item["root"]
        meta = json.loads((root / "package.json").read_text(encoding="utf-8"))
        name, version = str(meta["name"]), str(meta["version"])
        declared = _declared(meta)
        key = f"{name}@{version}"
        try:
            ok = bool(declared) and spdx_allowed(declared)
        except LicenceError as err:
            ok, declared = False, f"{declared} ({err})"
        if not ok:
            problems.append(
                f"{key}: licence {declared or 'not declared'!r} is not on the allow list"
            )
        texts = sorted(p for p in root.iterdir() if p.is_file() and _LICENCE_FILE.match(p.name))
        source = "package"
        if not texts and key in supplements:
            sup = supplements[key]
            if sup["license"] != declared:
                problems.append(f"{key}: supplement says {sup['license']}, package.json {declared}")
            texts = [LICENCES / sup["text"]]
            source = "supplement"
            used_supplements.add(key)
        if not texts:
            problems.append(f"{key}: no licence text in the package (add a reviewed supplement)")
            continue
        sub = out / key.replace("/", "__")
        sub.mkdir()
        files = []
        for t in texts:
            shutil.copyfile(t, sub / t.name)
            files.append(f"LICENSES/{sub.name}/{t.name}")
        entries.append(
            {
                "name": name,
                "version": version,
                "license": declared,
                "source": source,
                "path": item["root"],
                "chunks": item["chunks"],
                "files": files,
            }
        )
    for stale in sorted(set(supplements) - used_supplements - {"_comment"}):
        problems.append(f"supplement {stale} is not used by the bundle (remove or update it)")
    client = json.loads(UPSTREAM_LOCK.read_text(encoding="utf-8"))["client"]
    sub = out / f"neutralino.js@{client['tag'].lstrip('v')}"
    sub.mkdir()
    shutil.copyfile(CLIENT_LICENSE, sub / "LICENSE")
    entries.append(
        {
            "name": "neutralino.js (@neutralinojs/lib client)",
            "version": client["tag"].lstrip("v"),
            "license": client["license"],
            "source": "upstream-lock",
            "path": "neutralino.js",
            "chunks": ["neutralino.js"],
            "files": [f"LICENSES/{sub.name}/LICENSE"],
        }
    )
    if problems:
        raise LicenceError("\n".join(problems))
    (out / "packages.json").write_text(
        json.dumps({"schema_version": 1, "allowed": sorted(ALLOWED), "packages": entries}, indent=1)
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return entries


def check_licences(base: Path) -> list[str]:
    """Problems of the staged licence manifest (empty list: fine)."""
    mf = base / "LICENSES" / "packages.json"
    if not mf.is_file():
        return ["missing LICENSES/packages.json (licence manifest)"]
    problems: list[str] = []
    for e in json.loads(mf.read_text(encoding="utf-8"))["packages"]:
        key = f"{e['name']}@{e['version']}"
        try:
            if not spdx_allowed(str(e["license"])):
                problems.append(f"{key}: licence {e['license']!r} is not on the allow list")
        except LicenceError as err:
            problems.append(f"{key}: {err}")
        if not e["files"]:
            problems.append(f"{key}: no licence text")
        for f in e["files"]:
            if not (base / f).is_file() or (base / f).stat().st_size == 0:
                problems.append(f"{key}: licence text {f} missing or empty")
    return problems


def check(dest: Path = DEST, target: str = "renderer") -> int:
    mf = dest / "manifest.json"
    if not mf.is_file():
        print(f"missing {mf}; run tools/build_assets.py --target {target}", file=sys.stderr)
        return 1
    data = json.loads(mf.read_text(encoding="utf-8"))
    bad = 0
    for rel, digest in data["files"].items():
        p = dest / rel
        if not p.is_file() or sha256(p) != digest:
            print(f"modified or missing: {rel}", file=sys.stderr)
            bad += 1
    extra = (
        {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}
        - set(data["files"])
        - {"manifest.json"}
    )
    for rel in sorted(extra):
        print(f"unexpected file: {rel}", file=sys.stderr)
        bad += 1
    if data.get("source_digest") != source_digest(target):
        print(f"{target} assets are stale (sources changed since the build)", file=sys.stderr)
        bad += 1
    for problem in check_licences(dest):
        print(f"licence: {problem}", file=sys.stderr)
        bad += 1
    if bad:
        print("run: uv run python tools/build_assets.py", file=sys.stderr)
        return 1
    n = len(
        json.loads((dest / "LICENSES" / "packages.json").read_text(encoding="utf-8"))["packages"]
    )
    print(
        f"{target} assets OK ({len(data['files'])} files, build {data['build'][:12]}, "
        f"{n} bundled packages with allowed licences)"
    )
    return 0


def build(dest: Path = DEST, build_dir: Path = BUILD, target: str = "renderer") -> int:
    digest = source_digest(target)
    env = {**os.environ, "VITE_RENDERER_BUILD": digest[:16]}
    npm = shutil.which("npm")
    if npm is None:
        print(f"npm is required to build the {target} (maintainers only)", file=sys.stderr)
        return 4
    subprocess.run(
        [npm, "run", "--silent", TARGETS[target][0], "--", "--outDir", str(build_dir)],
        cwd=REPO,
        env=env,
        check=True,
    )
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for p in build_dir.rglob("*"):
        if p.is_file() and p.name not in ("vite-manifest.json", "bundle-packages.json"):
            rel = p.relative_to(build_dir)
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest / rel)
    shutil.copyfile(CLIENT, dest / "neutralino.js")
    if target == "renderer":  # application React modules import through these
        inject_importmap(dest / "index.html", write_shared(dest))
    try:
        licensed = install_licences(build_dir, dest)
    except LicenceError as err:
        shutil.rmtree(dest)
        print(f"licence check failed:\n{err}", file=sys.stderr)
        return 3
    files = {
        p.relative_to(dest).as_posix(): sha256(p) for p in sorted(dest.rglob("*")) if p.is_file()
    }
    size = sum((dest / r).stat().st_size for r in files)
    manifest = {
        "schema_version": 1,
        "protocol": 1,
        "build": digest[:16],
        "source_digest": digest,
        "files": files,
        "total_bytes": size,
    }
    (dest / "manifest.json").write_text(
        json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    print(
        f"{target} staged: {len(files)} files, {size / 1e6:.2f} MB, build {digest[:16]}, "
        f"{len(licensed)} bundled packages licensed"
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--out", type=Path, help="stage into this directory instead of the package")
    ap.add_argument(
        "--target",
        choices=(*TARGETS, "all"),
        help="what to build or check (default: all; with --out: renderer)",
    )
    a = ap.parse_args()
    target = a.target or ("renderer" if a.out else "all")
    if a.out and target == "all":
        ap.error("--out stages one target: give --target renderer or --target designer")
    status = 0
    for name in TARGETS if target == "all" else (target,):
        _script, build_dir, default_dest, _sources = TARGETS[name]
        dest = a.out.resolve() if a.out else default_dest
        if a.check:
            status = check(dest, name) or status
            continue
        status = build(dest, dest.parent / f".{dest.name}-vite" if a.out else build_dir, name)
        if status:
            return status
    return status


if __name__ == "__main__":
    raise SystemExit(main())
