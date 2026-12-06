"""``neutralino build --mode managed``: an installer bundle with a wheelhouse.

The bundle is the portable build (pinned runtime, ``app/``, vendored SDK,
``boot.py``, licences, manifest, checksums) plus:

* ``wheelhouse/`` - one wheel per pinned requirement, for the target CPython
  version, ABI and platform, each matching a ``--hash`` of the requirements;
* ``requirements.lock.txt`` - the pinned requirements with their hashes;
* ``install.sh``/``install.py`` - creates ``<data>/<app-id>/versions/<version>/``
  with an app-specific venv (``pip install --no-index --require-hashes`` from
  the bundled wheelhouse: never the network), the ``current.json`` pointer,
  a launcher in ``~/.local/bin`` and a ``.desktop`` entry;
* ``uninstall.sh``/``uninstall.py`` - removes the installed versions, pointer,
  launcher and desktop entry; keeps the app's data unless ``--purge``.

The wheels come from ``pip download --only-binary=:all:`` for the target
(``--python-version``/``--platform``), or from a user-supplied ``--wheelhouse``
(no network). Either way every wheel is checked here: right name and version,
a hash listed in the requirements, tags compatible with the target. Linux is
the supported target; other platforms are refused explicitly.
"""

from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .._appconfig import AppConfig, load_app_toml
from .._icon import project_icon
from .._markers import evaluate_marker, linux_environment
from ..errors import UnsupportedError, ValidationError
from ..updates._layout import DESKTOP_MARKER, LAUNCHER_MARKER, MANAGED_NAMES, MENU_ICON
from . import packaging
from .files import relative_inside
from .templates import slugify

__all__ = [
    "ManagedResult",
    "Requirement",
    "Target",
    "build_managed",
    "parse_requirements",
    "parse_wheel_name",
    "select_wheels",
]

_HASH_RE = re.compile(r"--hash[=\s]sha256:([0-9a-fA-F]{64})")
_REQ_RE = re.compile(
    r"(?P<name>[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)"
    r"(?:\s*\[(?P<extras>[A-Za-z0-9._,\s-]*)\])?"
    r"\s*==\s*(?P<version>[A-Za-z0-9.+!_-]+)"
    r"(?P<rest>.*)"
)
_PY_RE = re.compile(r"3\.(\d{1,2})")
# Vendored into every build (packaging._SDK_DISTRIBUTIONS), never installed from a lock.
_VENDORED = frozenset({"neutralino-python", "websockets"})


def canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


@dataclass(frozen=True)
class Requirement:
    name: str  # canonical
    version: str
    hashes: frozenset[str]
    line: str  # the requirement as written (normalised whitespace)


def parse_requirements(
    text: str, source: str = "requirements", target: Target | None = None
) -> list[Requirement]:
    """Pinned ``name==version --hash=sha256:...`` lines only.

    Refused: options (``-r``, ``-e``, ``--index-url``, ...), URLs and paths,
    ranges and lines without a sha256 hash: the bundle must say exactly which
    file is installed, and nothing is resolved later. Environment markers
    (``uv export`` writes them) are evaluated for ``target`` and a line whose
    marker is false is left out (spec 23 D4); without a target they are
    refused.
    """
    logical: list[str] = []
    buf = ""
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        logical.append(buf + line)
        buf = ""
    if buf:
        logical.append(buf)
    reqs: dict[str, Requirement] = {}
    for line in logical:
        stripped = re.sub(r"(^|\s)#.*$", "", line).strip()
        if not stripped:
            continue
        where = f"{source}: {stripped[:80]!r}"
        if stripped.startswith("-"):
            raise ValidationError(
                f"{where}: options are not supported in a managed build (no -r/-e/--index-url; "
                "list every pinned requirement with its --hash)"
            )
        m = _REQ_RE.fullmatch(stripped)
        if m is None:
            raise ValidationError(
                f"{where}: pin every requirement exactly as name==version with --hash=sha256:... "
                "(e.g. uv pip compile --generate-hashes); URLs, paths and ranges are refused"
            )
        rest = m.group("rest")
        if ";" in rest:
            if target is None:
                raise ValidationError(
                    f"{where}: environment markers are not supported; export the lock for the "
                    "target platform and Python version"
                )
            rest, _, marker = rest.partition(";")
            rest += " " + " ".join(f"--hash=sha256:{h}" for h in _HASH_RE.findall(marker))
            marker = _HASH_RE.sub("", marker)
            env = linux_environment(target.python, target.machine)
            if not evaluate_marker(marker, env, where):
                continue
        hashes = frozenset(h.lower() for h in _HASH_RE.findall(rest))
        leftover = _HASH_RE.sub("", rest).strip()
        if leftover:
            raise ValidationError(f"{where}: unexpected text {leftover[:40]!r}")
        if not hashes:
            raise ValidationError(f"{where}: no --hash=sha256:... (hashes are required)")
        name = canonical(m.group("name"))
        if name in reqs:
            raise ValidationError(f"{where}: {name} is listed twice")
        extras = m.group("extras")
        spec = f"{m.group('name')}{f'[{extras}]' if extras else ''}=={m.group('version')}"
        reqs[name] = Requirement(name, m.group("version"), hashes, spec)
    return list(reqs.values())


# ------------------------------------------------------------------ targets
_LEGACY_MANYLINUX = {"manylinux1": 5, "manylinux2010": 12, "manylinux2014": 17}


@dataclass(frozen=True)
class Target:
    python: str  # "3.12"
    machine: str  # "x86_64"
    platforms: tuple[str, ...]

    @property
    def nodot(self) -> str:
        return self.python.replace(".", "")

    @property
    def minor(self) -> int:
        return int(self.python.split(".")[1])

    def interpreters(self) -> set[str]:
        return {f"cp{self.nodot}", f"py{self.nodot}", "py3"} | {
            f"py3{m}" for m in range(self.minor + 1)
        }

    def compatible(self, py: str, abi: str, plat: str) -> bool:
        if plat != "any" and plat not in self.platforms:
            return False
        if abi == f"cp{self.nodot}":
            return py == f"cp{self.nodot}"
        if abi == "abi3":
            m = re.fullmatch(r"cp3(\d+)", py)
            return m is not None and int(m.group(1)) <= self.minor
        if abi == "none":
            return py in self.interpreters()
        return False

    def to_json(self) -> dict[str, Any]:
        return {
            "implementation": "cp",
            "python": self.python,
            "abi": [f"cp{self.nodot}", "abi3", "none"],
            "machine": self.machine,
            "platforms": list(self.platforms),
        }


def _glibc_minor() -> int | None:
    lib, version = platform.libc_ver()
    m = re.fullmatch(r"2\.(\d+)", version or "")
    return int(m.group(1)) if lib == "glibc" and m else None


def default_platforms(machine: str | None = None, glibc_minor: int | None = None) -> list[str]:
    """manylinux tags this Linux machine can run (as pip computes them)."""
    if not sys.platform.startswith("linux"):
        raise UnsupportedError(
            "managed packaging targets Linux; on other systems pass --platform explicitly "
            "only to prepare a Linux bundle (installing is supported on Linux only)"
        )
    arch = (machine or platform.machine()).lower()
    arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(arch, arch)
    top = glibc_minor if glibc_minor is not None else _glibc_minor()
    if top is None:
        raise UnsupportedError("no glibc detected (musl is not supported): pass --platform")
    tags = [f"manylinux_2_{n}_{arch}" for n in range(top, 4, -1)]
    tags += [f"{legacy}_{arch}" for legacy, n in _LEGACY_MANYLINUX.items() if n <= top]
    return tags


def _machine_of(platforms: Sequence[str]) -> str:
    for tag in platforms:
        m = re.fullmatch(r"(?:manylinux_\d+_\d+|manylinux\d+|musllinux_\d+_\d+|linux)_(.+)", tag)
        if m:
            return m.group(1)
    raise ValidationError(
        f"--platform {', '.join(platforms)}: managed packaging targets Linux "
        "(manylinux_*_<arch>, manylinux2014_<arch> or linux_<arch> tags)"
    )


def make_target(python_version: str | None, platforms: Sequence[str] | None) -> Target:
    py = python_version or f"{sys.version_info.major}.{sys.version_info.minor}"
    m = _PY_RE.fullmatch(py)
    if m is None or int(m.group(1)) < 11:
        raise ValidationError(f"--python-version {py!r}: expected 3.Y with Y >= 11 (e.g. 3.12)")
    plats = list(dict.fromkeys(platforms)) if platforms else default_platforms()
    for tag in plats:
        if not re.fullmatch(r"[a-z0-9_]{1,64}", tag):
            raise ValidationError(f"--platform {tag!r}: not a wheel platform tag")
    machines = {_machine_of([t]) for t in plats}
    if len(machines) != 1:
        raise ValidationError(f"--platform tags name several machines: {sorted(machines)}")
    return Target(py, machines.pop(), tuple(plats))


# ------------------------------------------------------------------- wheels
@dataclass(frozen=True)
class Wheel:
    path: Path
    name: str  # canonical
    version: str
    tags: tuple[tuple[str, str, str], ...]
    sha256: str


def parse_wheel_name(filename: str) -> tuple[str, str, tuple[tuple[str, str, str], ...]]:
    if not filename.endswith(".whl"):
        raise ValidationError(f"{filename}: not a wheel")
    parts = filename[:-4].split("-")
    if len(parts) not in (5, 6):
        raise ValidationError(f"{filename}: not a valid wheel file name")
    name, version = parts[0], parts[1]
    py, abi, plat = parts[-3], parts[-2], parts[-1]
    tags = tuple(
        (p, a, pl) for p in py.split(".") for a in abi.split(".") for pl in plat.split(".")
    )
    return canonical(name), version, tags


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _scan(directory: Path) -> list[Wheel]:
    if not directory.is_dir():
        raise ValidationError(f"--wheelhouse {directory}: not a directory")
    wheels: list[Wheel] = []
    for p in sorted(directory.iterdir()):
        if p.suffix != ".whl":
            continue
        if p.is_symlink() or not p.is_file():
            raise ValidationError(f"{p}: wheels must be regular files (not links)")
        name, version, tags = parse_wheel_name(p.name)
        wheels.append(Wheel(p, name, version, tags, _sha256(p)))
    return wheels


def select_wheels(reqs: Sequence[Requirement], directory: Path, target: Target) -> list[Wheel]:
    """One wheel per requirement: same name and version, compatible with
    ``target``, its sha256 listed in the requirement. Anything else is a
    validation error naming the wheel and the expected tags."""
    wheels = _scan(directory)
    chosen: list[Wheel] = []
    expected = (
        f"CPython {target.python} (cp{target.nodot}/abi3/none) on "
        f"{target.platforms[0]}{' ...' if len(target.platforms) > 1 else ''} or any"
    )
    for req in reqs:
        same = [w for w in wheels if w.name == req.name and w.version == req.version]
        if not same:
            raise ValidationError(
                f"no wheel for {req.line} in {directory} (managed packages install wheels only; "
                "sdists are never built)"
            )
        fitting = [w for w in same if any(target.compatible(*t) for t in w.tags)]
        if not fitting:
            names = ", ".join(w.path.name for w in same)
            raise ValidationError(
                f"wrong ABI or platform: {names} cannot be installed on the target, which needs "
                f"{expected}; download wheels for the target (--python-version/--platform) or "
                "pass a matching --wheelhouse"
            )
        hashed = [w for w in fitting if w.sha256 in req.hashes]
        if not hashed:
            raise ValidationError(
                f"hash mismatch: {fitting[0].path.name} has sha256 {fitting[0].sha256}, which "
                f"is not listed for {req.line}"
            )
        chosen.append(hashed[0])
    return chosen


def wheel_modules(wheel: Path) -> list[str]:
    """Top-level import names a wheel installs (from its file list)."""
    names: set[str] = set()
    with zipfile.ZipFile(wheel) as z:
        for info in z.infolist():
            first = info.filename.split("/", 1)[0]
            if first.endswith((".dist-info", ".data")) or not first:
                continue
            mod = first.split(".", 1)[0] if "/" not in info.filename else first
            if mod.isidentifier():
                names.add(mod)
    return sorted(names)


_DIST_NAME_RE = re.compile(r"\s*([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)")


def wheel_requires(wheel: Path) -> set[str]:
    """Canonical names in a wheel's ``Requires-Dist``, whatever their markers
    (a marker that may hold counts: keeping a pinned wheel is harmless)."""
    with zipfile.ZipFile(wheel) as z:
        meta = [n for n in z.namelist() if re.fullmatch(r"[^/]+\.dist-info/METADATA", n)]
        if len(meta) != 1:
            raise ValidationError(f"{wheel.name}: expected one .dist-info/METADATA")
        text = z.read(meta[0]).decode("utf-8", "replace")
    names: set[str] = set()
    for line in text.split("\n\n", 1)[0].splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip().lower() == "requires-dist":
            m = _DIST_NAME_RE.match(value)
            if m is not None:
                names.add(canonical(m.group(1)))
    return names


def keep_required_vendored(
    reqs: Sequence[Requirement], chosen: Sequence[Wheel], directory: Path, target: Target
) -> tuple[list[Requirement], list[Wheel], list[str]]:
    """Split the vendored distributions out of ``reqs`` unless a packaged wheel
    requires them (transitively): the app imports the vendored copies, but the
    venv's ``pip install --require-hashes`` resolves dependencies, so a wheel
    that needs websockets or the SDK needs them installed beside it.

    ``chosen`` are the wheels of the non-vendored requirements. Returns the
    requirements and wheels to ship, in ``reqs`` order, and the notes."""
    vendored = {r.name: r for r in reqs if r.name in _VENDORED}
    kept: dict[str, Wheel] = {}
    by: dict[str, str] = {}
    queue = list(chosen)
    while queue:
        wheel = queue.pop(0)
        for dep in sorted(wheel_requires(wheel.path) & _VENDORED - kept.keys()):
            req = vendored.get(dep)
            if req is None:
                raise ValidationError(
                    f"{wheel.name} requires {dep}, which the requirements do not pin: the build "
                    f"vendors {dep} for the app, but the venv installs {wheel.name} with its "
                    f"dependencies; pin {dep} with its --hash in the requirements"
                )
            (kept[dep],) = select_wheels([req], directory, target)
            by[dep] = wheel.name
            queue.append(kept[dep])
    notes = [
        f"kept {vendored[n].name}=={vendored[n].version} in the venv: {by[n]} requires it "
        "(the app imports the vendored copy)"
        for n in sorted(kept)
    ]
    left = [r for r in reqs if r.name in vendored and r.name not in kept]
    if left:
        names = ", ".join(f"{r.name}=={r.version}" for r in sorted(left, key=lambda r: r.name))
        notes.append(f"left out {names}: the build vendors the SDK it runs with")
    ship = [r for r in reqs if r.name not in vendored or r.name in kept]
    wheels = {w.name: w for w in chosen} | kept
    return ship, [wheels[r.name] for r in ship], notes


# -------------------------------------------------------------- pip download
def _find_pip(target: Target, scratch: Path) -> list[str]:
    """A pip to download with: this Python's, pythonX.Y's or python3's; else
    one bootstrapped offline (ensurepip) into a throw-away venv in ``scratch``.
    Any pip works: the target is given explicitly (--python-version/--platform)."""
    candidates = [sys.executable, shutil.which(f"python{target.python}"), shutil.which("python3")]
    found = list(dict.fromkeys(c for c in candidates if c))
    for py in found:
        probe = subprocess.run(
            [py, "-m", "pip", "--version"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if probe.returncode == 0:
            return [py, "-m", "pip"]
    try:
        return _bootstrap_pip(found, scratch)
    except UnsupportedError:
        raise UnsupportedError(
            "pip is needed to download the wheels (none of this Python, "
            f"python{target.python} or python3 has pip or ensurepip); install pip, or pass "
            "--wheelhouse DIR with the wheels"
        ) from None


def _venv_python(venv: Path, *, windows: bool = os.name == "nt") -> Path:
    return venv / "Scripts" / "python.exe" if windows else venv / "bin" / "python"


def _bootstrap_pip(pythons: Sequence[str], scratch: Path) -> list[str]:
    """pip in a throw-away venv (``venv`` runs ensurepip, offline) from the first
    of ``pythons`` that can make one."""
    for n, py in enumerate(pythons):
        venv = scratch / f"pip-{n}"
        made = subprocess.run(
            [py, "-m", "venv", str(venv)],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        vpy = _venv_python(venv)
        if made.returncode == 0 and vpy.exists():
            return [str(vpy), "-m", "pip"]
    raise UnsupportedError("no Python could make a venv with pip (ensurepip)")


_NETWORK_ERRORS = (
    "NewConnectionError",
    "Temporary failure in name resolution",
    "Network is unreachable",
    "Failed to establish a new connection",
    "ConnectTimeoutError",
    "ProxyError",
)


def download_wheels(requirements: Path, dest: Path, target: Target) -> None:
    scratch = Path(tempfile.mkdtemp(prefix="neutralino-pip-"))
    try:
        _download(requirements, dest, target, _find_pip(target, scratch))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _download(requirements: Path, dest: Path, target: Target, pip: list[str]) -> None:
    cmd = [
        *pip,
        "download",
        "--only-binary=:all:",
        "--implementation",
        "cp",
        "--python-version",
        target.python,
        "--abi",
        f"cp{target.nodot}",
        "--abi",
        "abi3",
        "--abi",
        "none",
        *(arg for tag in target.platforms for arg in ("--platform", tag)),
        "--require-hashes",
        "--disable-pip-version-check",
        "--no-input",
        "--dest",
        str(dest),
        "-r",
        str(requirements),
    ]
    env = {k: v for k, v in os.environ.items() if not k.startswith("PIP_")}
    r = subprocess.run(
        cmd, capture_output=True, encoding="utf-8", errors="replace", env=env, check=False
    )
    if r.returncode != 0:
        tail = (r.stderr or r.stdout)[-1200:]
        if any(marker in tail for marker in _NETWORK_ERRORS):
            raise UnsupportedError(
                f"pip download failed: no network? ({tail.strip()[-300:]}); "
                "pass --wheelhouse DIR to build offline"
            )
        raise ValidationError(f"pip download failed (exit {r.returncode}): {tail.strip()}")


# -------------------------------------------------------------------- build
@dataclass
class ManagedResult:
    out: Path
    files: int
    wheels: int
    manifest: dict[str, Any] = field(default_factory=dict[str, Any])
    notes: list[str] = field(default_factory=list[str])
    """What the build decided for the user (requirements source, dropped lines)."""


def _uv_export(project: Path, dest: Path) -> Path:
    """``uv export`` of the project's ``uv.lock`` (no resolution, no network:
    ``--frozen``), the requirements of a uv project (spec 23 D4)."""
    uv = shutil.which("uv")
    if uv is None:
        raise UnsupportedError(
            f"{project / 'uv.lock'} is the requirements source of this project, but uv is not "
            "on PATH; install uv, or name a requirements file with --requirements or "
            "[package].requirements"
        )
    out = dest / "uv-export.txt"
    cmd = [uv, "export", "--frozen", "--format", "requirements-txt", "--no-dev"]
    cmd += ["--no-emit-project", "--no-header", "--quiet", "--output-file", str(out)]
    # The SDK is vendored into every build and never installed from a uv lock,
    # which may take it from a local path or wheel (no hash to check).
    # websockets is emitted: a locked library may require it (keep_required_vendored).
    cmd += ["--no-emit-package", "neutralino-python"]
    r = subprocess.run(
        cmd, cwd=project, capture_output=True, encoding="utf-8", errors="replace", check=False
    )
    if r.returncode != 0 or not out.is_file():
        tail = (r.stderr or r.stdout).strip()[-600:]
        raise ValidationError(f"uv export failed (exit {r.returncode}): {tail}")
    return out


def _requirements_path(
    project: Path, cfg: AppConfig, given: str | None, scratch: Path, notes: list[str]
) -> Path | None:
    """The requirements of a managed build: ``given``, ``[package].requirements``,
    ``requirements.txt``, else ``uv export`` of ``uv.lock`` (with a
    ``pyproject.toml`` next to it); None for none."""
    if (
        given is None
        and "requirements" not in cfg.package
        and not (project / "requirements.txt").exists()
        and (project / "uv.lock").is_file()
        and (project / "pyproject.toml").is_file()  # a uv project, not a stray lock
    ):
        notes.append("requirements: uv.lock (uv export --frozen --no-dev --no-emit-project)")
        notes.append("left out neutralino-python: the build vendors the SDK it runs with")
        return _uv_export(project, scratch)
    if given is not None:
        path = Path(given)
    elif "requirements" in cfg.package:
        rel = relative_inside("[package].requirements", cfg.package["requirements"])
        path = project.joinpath(*rel.parts)
    else:
        path = project / "requirements.txt"
        if not path.exists():
            return None
    if path.is_symlink() or not path.is_file():
        raise ValidationError(f"requirements {path}: not a regular file")
    return path


def build_managed(
    project: Path,
    *,
    entry: str | None = None,
    out: Path | None = None,
    frontend_dir: str = "frontend",
    frontend_cmd: Sequence[str] | None = None,
    vendor: Sequence[str] = (),
    requirements: str | None = None,
    wheelhouse: Path | None = None,
    python_version: str | None = None,
    platforms: Sequence[str] | None = None,
    runtime_path: Path | None = None,
) -> ManagedResult:
    project = project.resolve()
    if not (project / "app.toml").is_file():
        raise ValidationError(
            f"{project / 'app.toml'} is missing: a managed build needs the application id, "
            "name and version (neutralino init --template ... writes one)"
        )
    cfg = load_app_toml(project / "app.toml")
    target = make_target(python_version, platforms)
    notes: list[str] = []
    with tempfile.TemporaryDirectory(prefix="neutralino-wheels-") as tmp:
        scratch = Path(tmp) / "requirements"
        scratch.mkdir()
        req_path = _requirements_path(project, cfg, requirements, scratch, notes)
        reqs = (
            parse_requirements(req_path.read_text("utf-8"), str(req_path), target)
            if req_path
            else []
        )
        if req_path is not None:
            # What pip downloads: the lines that apply to the target, markers gone.
            req_path = scratch / "target.txt"
            req_path.write_text(
                "".join(
                    f"{r.line} {' '.join(f'--hash=sha256:{h}' for h in sorted(r.hashes))}\n"
                    for r in reqs
                ),
                encoding="utf-8",
            )
        source = wheelhouse.resolve() if wheelhouse is not None else Path(tmp)
        if reqs and wheelhouse is None and req_path is not None:
            download_wheels(req_path, source, target)
        # The SDK and websockets are vendored into every build (spec 23 M0): a
        # locked copy is a second install in the venv, so it ships only when a
        # packaged wheel requires it.
        own = [r for r in reqs if r.name not in _VENDORED]
        chosen = select_wheels(own, source, target) if own else []
        reqs, chosen, kept_notes = keep_required_vendored(reqs, chosen, source, target)
        notes += kept_notes
        modules = [m for w in chosen for m in wheel_modules(w.path)]
        chosen_hash = {w.name: w.sha256 for w in chosen}

        def extend(stage: Path, manifest: dict[str, Any]) -> None:
            house = stage / "wheelhouse"
            house.mkdir()
            for w in chosen:
                shutil.copyfile(w.path, house / w.path.name)
                if _sha256(house / w.path.name) != w.sha256:
                    raise ValidationError(f"{w.path.name} changed while it was copied")
            lock = "".join(f"{r.line} --hash=sha256:{chosen_hash[r.name]}\n" for r in reqs)
            (stage / "requirements.lock.txt").write_text(lock, encoding="utf-8")
            # The menu icon (spec 24 D5): the declared one at full size, else
            # the generated default.
            (stage / "icon.png").write_bytes(project_icon(project, cfg))
            for name, text in (("install.py", INSTALL_PY), ("uninstall.py", UNINSTALL_PY)):
                (stage / name).write_text(text, encoding="utf-8")
            for name, text in (("install.sh", INSTALL_SH), ("uninstall.sh", UNINSTALL_SH)):
                (stage / name).write_text(text, encoding="utf-8")
                (stage / name).chmod(0o755)
            manifest.update(
                mode="managed",
                app={
                    "id": cfg.id,
                    "name": cfg.name,
                    "version": cfg.version,
                    "entry": cfg.entry,
                    "icon": "icon.png",
                },
                target=target.to_json(),
                wheels=[
                    {
                        "file": w.path.name,
                        "name": w.name,
                        "version": w.version,
                        "sha256": w.sha256,
                        "modules": wheel_modules(w.path),
                    }
                    for w in chosen
                ],
                requires=(
                    f"CPython {target.python} with venv/ensurepip on Linux {target.machine} "
                    "and the system WebView libraries; no Node, no network at install or run"
                ),
                wheel_source="--wheelhouse" if wheelhouse is not None else "pip download",
            )

        result = packaging.build(
            project,
            entry=entry or cfg.entry,
            out=out,
            frontend_dir=frontend_dir,
            frontend_cmd=frontend_cmd,
            runtime_path=runtime_path,
            vendor=vendor,
            extra_modules=modules,
            extend=extend,
            out_name=f"{slugify(project.name)}-managed",
        )
    return ManagedResult(result.out, result.files, len(chosen), result.manifest, notes)


# ----------------------------------------------------- generated (fixed) text
INSTALL_SH = """#!/bin/sh
# Installer generated by neutralino-python (fixed text; install.py reads
# manifest.json). Needs the CPython version named in manifest.json: $PYTHON,
# else python3 (install.py switches to pythonX.Y on PATH when that matches).
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
exec "${PYTHON:-python3}" -I "$HERE/install.py" "$@"
"""

UNINSTALL_SH = """#!/bin/sh
# Uninstaller generated by neutralino-python (fixed text). Keeps the app's
# data and settings; --purge removes them too.
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
exec "${PYTHON:-python3}" -I "$HERE/uninstall.py" "$@"
"""

_COMMON_TEMPLATE = r'''
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys

ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.]{0,127}")
SEMVER_RE = re.compile(
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
)
# neutralino.updates._layout.LAUNCHER_MARKER / DESKTOP_MARKER: only files that
# carry them are replaced or removed
MARKER = @LAUNCHER_MARKER@
DESKTOP_MARKER = @DESKTOP_MARKER@
EXIT_FAILED, EXIT_VALIDATION, EXIT_ENVIRONMENT = 1, 3, 4
# neutralino.updates._layout.MANAGED_NAMES: everything the installers, the
# updater and the launcher write in <data>/<app-id>/ (the rest is user data)
MANAGED_NAMES = @MANAGED_NAMES@
MENU_ICON = @MENU_ICON@
LAUNCHER_SRC = ("vendor", "neutralino", "updates", "_layout.py")


def fail(code, message):
    sys.stderr.write("error: " + message + "\n")
    raise SystemExit(code)


def xdg(key, *fallback):
    value = os.environ.get(key, "")
    if value and os.path.isabs(value):
        return value
    return os.path.join(os.path.expanduser("~"), *fallback)


def app_paths(app_id):
    return {
        "data": os.path.join(xdg("XDG_DATA_HOME", ".local", "share"), app_id),
        "config": os.path.join(xdg("XDG_CONFIG_HOME", ".config"), app_id),
        "cache": os.path.join(xdg("XDG_CACHE_HOME", ".cache"), app_id),
        "state": os.path.join(xdg("XDG_STATE_HOME", ".local", "state"), app_id),
        "bin": os.path.join(os.path.expanduser("~"), ".local", "bin"),
        "applications": os.path.join(xdg("XDG_DATA_HOME", ".local", "share"), "applications"),
    }


def read_app(manifest):
    app = manifest.get("app") or {}
    app_id, version, name = app.get("id"), app.get("version"), app.get("name")
    if not isinstance(app_id, str) or not ID_RE.fullmatch(app_id) or ".." in app_id:
        fail(EXIT_VALIDATION, "manifest.json has an invalid application id %r" % (app_id,))
    if not isinstance(version, str) or not SEMVER_RE.fullmatch(version):
        fail(EXIT_VALIDATION, "manifest.json has an invalid version %r" % (version,))
    if not isinstance(name, str) or any(ord(c) < 32 or ord(c) == 127 for c in name):
        fail(EXIT_VALIDATION, "manifest.json has an invalid name")
    return app_id, version, name


def lock(data_dir):
    # install.lock, shared with the updater and every installer: never wait
    # behind (or race) another installation or update.
    os.makedirs(data_dir, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(data_dir, "install.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        fail(EXIT_FAILED, "another installation or update in %s is in progress (install.lock "
             "is held); try again when it has finished" % (data_dir,))
    return fd


def not_running(data, app_id, action):
    # The running app holds <data>/.launch.lock (the launcher passes it on):
    # never remove or replace the files of a running application. Returns the
    # held lock (None if there is no lock file).
    path = os.path.join(data, ".launch.lock")
    if os.path.islink(path) or not os.path.isfile(path):
        return None
    fd = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        fail(EXIT_FAILED, "%s is running; close it, then %s again" % (app_id, action))
    return fd


def ours(path, needle):
    # a regular file (never a link) written by one of this package's installers
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return needle in f.read(4096)
    except OSError:
        return False


def write_json_atomic(path, data):
    write_bytes_atomic(path, (json.dumps(data, indent=2) + "\n").encode("utf-8"), 0o600)


def write_bytes_atomic(path, data, mode):
    tmp = "%s.tmp-%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    dfd = os.open(os.path.dirname(path), os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def remove_path(path):
    """Remove a file, a link (never followed) or a directory tree."""
    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
        return True
    if os.path.isdir(path):
        shutil.rmtree(path)
        return True
    return False
'''

_COMMON_PY = (
    _COMMON_TEMPLATE.replace("@MANAGED_NAMES@", repr(MANAGED_NAMES))
    .replace("@LAUNCHER_MARKER@", repr(LAUNCHER_MARKER))
    .replace("@DESKTOP_MARKER@", repr(DESKTOP_MARKER))
    .replace("@MENU_ICON@", repr(MENU_ICON))
)

INSTALL_PY = (
    '''"""Installer generated by neutralino-python (fixed text, same in every bundle).

    install.sh [--reinstall] [--no-desktop]

Creates <data>/<app-id>/versions/<version>/ (app, runtime, vendored SDK and a
venv whose packages come only from the bundled wheelhouse: pip --no-index
--require-hashes), points <data>/<app-id>/current.json at it, and writes a
launcher in ~/.local/bin and a desktop entry. <data> is $XDG_DATA_HOME or
~/.local/share. Exit codes: 0 ok, 1 failed, 2 usage, 3 wrong package or
interpreter, 4 environment (not Linux, no venv/ensurepip).
"""
'''
    + _COMMON_PY
    + r"""
import platform
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
COPY = ("app", "runtime", "vendor", "licenses", "boot.py", "manifest.json", "checksums.txt",
        "requirements.lock.txt", "uninstall.py")
LEGACY = {"manylinux1": 5, "manylinux2010": 12, "manylinux2014": 17}
BUNDLE_ICON = "icon.png"


def check_interpreter(target):
    want = target["python"]
    have = "%d.%d" % sys.version_info[:2]
    if sys.implementation.name == "cpython" and have == want:
        return
    other = shutil.which("python" + want)
    if other and not os.environ.get("NEUTRALINO_INSTALL_REEXEC"):
        os.environ["NEUTRALINO_INSTALL_REEXEC"] = "1"
        os.execv(other, [other, "-I", os.path.abspath(__file__)] + sys.argv[1:])
    fail(EXIT_VALIDATION, "this package was built for CPython %s (wheels for cp%s); this is %s %s. "
         "Run it with that interpreter, e.g. PYTHON=python%s %s"
         % (want, want.replace(".", ""), platform.python_implementation(), have, want,
            os.path.join(HERE, "install.sh")))


def check_platform(target, wheels):
    if not sys.platform.startswith("linux"):
        fail(EXIT_ENVIRONMENT, "managed installs are supported on Linux only")
    machine = platform.machine().lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    if machine != target["machine"]:
        fail(EXIT_VALIDATION, "this package is for %s; this machine is %s"
             % (target["machine"], machine))
    lib, ver = platform.libc_ver()
    m = re.fullmatch(r"2\.(\d+)", ver or "")
    glibc = int(m.group(1)) if lib == "glibc" and m else None
    for w in wheels:
        plats = w["file"][:-4].split("-")[-1].split(".")
        ok = False
        for tag in plats:
            if tag == "any" or tag == "linux_" + machine:
                ok = True
            mm = re.fullmatch(r"manylinux_2_(\d+)_(.+)", tag)
            if mm and mm.group(2) == machine and glibc is not None and int(mm.group(1)) <= glibc:
                ok = True
            for legacy, n in LEGACY.items():
                if tag == legacy + "_" + machine and glibc is not None and n <= glibc:
                    ok = True
        if not ok:
            fail(EXIT_VALIDATION, "wrong platform: %s needs %s; this machine has %s %s"
                 % (w["file"], ", ".join(plats), lib or "no glibc", ver or ""))


def verify_checksums():
    try:
        lines = open(os.path.join(HERE, "checksums.txt"), encoding="utf-8").read().splitlines()
    except OSError as e:
        fail(EXIT_VALIDATION, "checksums.txt unreadable: %s" % (e,))
    listed = set()
    for line in lines:
        digest, _, rel = line.partition("  ")
        listed.add(rel)
        parts = rel.split("/")
        if not rel or any(p in ("", ".", "..") for p in parts) or rel.startswith("/"):
            fail(EXIT_VALIDATION, "checksums.txt names an invalid path %r" % (rel,))
        path = os.path.join(HERE, *parts)
        if os.path.islink(path) or not os.path.isfile(path):
            fail(EXIT_VALIDATION, "%s is missing or not a regular file" % (rel,))
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != digest:
            fail(EXIT_VALIDATION, "%s does not match checksums.txt (corrupted package)" % (rel,))
    # Nothing that is installed may be missing from checksums.txt (no extra
    # files, no links slipped into the bundle).
    for name in COPY + ("wheelhouse", BUNDLE_ICON):
        top = os.path.join(HERE, name)
        if os.path.islink(top):
            fail(EXIT_VALIDATION, "%s is a symlink" % (name,))
        if os.path.isfile(top) and name not in listed and name != "checksums.txt":
            fail(EXIT_VALIDATION, "%s is not listed in checksums.txt" % (name,))
        for root, dirs, files in os.walk(top):
            for entry in dirs + files:
                path = os.path.join(root, entry)
                rel = os.path.relpath(path, HERE).replace(os.sep, "/")
                if os.path.islink(path):
                    fail(EXIT_VALIDATION, "%s is a symlink" % (rel,))
                if entry in files and rel not in listed:
                    fail(EXIT_VALIDATION, "%s is not listed in checksums.txt" % (rel,))


def copy_bundle(dest):
    os.makedirs(dest)
    for name in COPY:
        src = os.path.join(HERE, name)
        if os.path.isdir(src):
            shutil.copytree(src, os.path.join(dest, name), symlinks=True)
        elif os.path.isfile(src):
            shutil.copy2(src, os.path.join(dest, name))


def clean_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PIP_", "PYTHON"))}
    env["PIP_CONFIG_FILE"] = os.devnull
    env["PIP_NO_INDEX"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    return env


def make_venv(dest, wheels):
    venv = os.path.join(dest, "venv")
    cmd = [sys.executable, "-m", "venv", venv]
    if not wheels:
        cmd.insert(3, "--without-pip")
    r = subprocess.run(
        cmd, capture_output=True, encoding="utf-8", errors="replace", env=clean_env()
    )
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip()[-600:]
        if "ensurepip" in msg:
            fail(EXIT_ENVIRONMENT, "this Python cannot create a virtual environment with pip "
                 "(ensurepip missing; Debian/Ubuntu: sudo apt install python3-venv): " + msg)
        fail(EXIT_FAILED, "creating the virtual environment failed: " + msg)
    py = os.path.join(venv, "bin", "python")
    if wheels:
        r = subprocess.run(
            [py, "-m", "pip", "install", "--no-index", "--find-links",
             os.path.join(HERE, "wheelhouse"), "--require-hashes", "--only-binary=:all:",
             "--no-input", "--disable-pip-version-check", "-r",
             os.path.join(HERE, "requirements.lock.txt")],
            capture_output=True, encoding="utf-8", errors="replace", env=clean_env())
        if r.returncode != 0:
            fail(EXIT_FAILED, "installing the bundled wheels failed (no network is used): "
                 + (r.stderr or r.stdout).strip()[-1200:])
    return py


def desktop_escape(text):
    return (text.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t")
            .replace("\r", "\\r"))


def exec_quote(path):
    quoted = '"' + re.sub(r'(["`$\\])', r"\\\1", path) + '"'
    return desktop_escape(quoted).replace("%", "%%")


def check_slot(path, marker):
    # Refuse (before installing anything) a launcher or menu entry name taken
    # by a file this package's installers did not write.
    if os.path.lexists(path) and not ours(path, marker):
        fail(EXIT_VALIDATION, "%s exists and was not written by this installer; "
             "remove it or rename it first" % (path,))
    return path


def check_launcher_slot(paths, app_id):
    return check_slot(os.path.join(paths["bin"], app_id), MARKER)


def check_desktop_slot(paths, app_id):
    entry = os.path.join(paths["applications"], app_id + ".desktop")
    return check_slot(entry, DESKTOP_MARKER + app_id)


def write_update_launcher(data):
    # <data>/launcher.py: neutralino.updates' launcher (stdlib only), which
    # applies pending/trial/rollback and starts versions/<v>/venv/bin/python.
    src = os.path.join(HERE, *LAUNCHER_SRC)
    try:
        with open(src, "rb") as f:
            code = f.read()
    except OSError as e:
        fail(EXIT_VALIDATION, "the bundle has no update launcher (%s)" % (e,))
    write_bytes_atomic(os.path.join(data, "launcher.py"), code, 0o644)


def write_launcher(paths, app_id):
    os.makedirs(paths["bin"], exist_ok=True)
    launcher = check_launcher_slot(paths, app_id)
    base = os.path.realpath(sys.executable)
    shebang = base + " -I" if re.fullmatch(r"[A-Za-z0-9_./+-]+", base) else "/usr/bin/env python3"
    text = (
        "#!%s\n%s for %s (generated; starts launcher.py, which picks the version)\n"
        "import os, sys\n"
        "DATA = %s\n"
        "LAUNCHER = os.path.join(DATA, 'launcher.py')\n"
        "if not os.path.isfile(LAUNCHER):\n"
        "    sys.exit('%s: %%s is missing; reinstall the application' %% LAUNCHER)\n"
        "os.execv(sys.executable,\n"
        "         [sys.executable, '-I', LAUNCHER, '--app-dir', DATA, '--'] + sys.argv[1:])\n"
    ) % (shebang, MARKER, app_id, json.dumps(paths["data"]), app_id)
    tmp = launcher + ".tmp-%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o755)
    os.replace(tmp, launcher)
    return launcher


def read_icon(manifest):
    # The bundle's icon.png (spec 24 D5), checked before anything is installed.
    rel = (manifest.get("app") or {}).get("icon")
    if rel is None:
        return None
    if rel != BUNDLE_ICON:
        fail(EXIT_VALIDATION, "manifest.json names an invalid icon %r" % (rel,))
    try:
        with open(os.path.join(HERE, rel), "rb") as f:
            png = f.read(8 * 1024 * 1024 + 1)
    except OSError as e:
        fail(EXIT_VALIDATION, "the package's %s is unreadable: %s" % (rel, e))
    if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) > 8 * 1024 * 1024:
        fail(EXIT_VALIDATION, "the package's %s is not a PNG file of at most 8 MiB" % (rel,))
    return png


def write_desktop(paths, app_id, name, launcher, icon):
    # Icon= names the copy in the install root by absolute path (no icon theme
    # sizes needed); StartupWMClass= is the app id, which the app's windows
    # report as WM_CLASS (and as the Wayland app id).
    os.makedirs(paths["applications"], exist_ok=True)
    entry = check_desktop_slot(paths, app_id)
    icon_line = "Icon=%s\n" % (desktop_escape(icon),) if icon else ""
    text = (
        "[Desktop Entry]\nType=Application\nVersion=1.5\nName=%s\nExec=%s\n%s"
        "StartupWMClass=%s\nTerminal=false\nCategories=Utility;\n%s%s\n"
    ) % (desktop_escape(name), exec_quote(launcher), icon_line, app_id, DESKTOP_MARKER, app_id)
    tmp = entry + ".tmp-%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, entry)
    return entry


def write_pointer(data, pointer, version):
    # The updater's pointer (schema 1): an explicit install is trusted (no
    # trial), keeps the version it replaces as the rollback target, drops any
    # pending/staged update and un-quarantines the version installed.
    old, raw = {}, None
    try:
        with open(pointer, "rb") as f:
            raw = f.read(64 * 1024)
        doc = json.loads(raw)
        if isinstance(doc, dict):
            old = doc
    except (OSError, ValueError):
        raw = None
    cur = old.get("current")
    previous = cur if isinstance(cur, str) and SEMVER_RE.fullmatch(cur) and cur != version else None
    quarantined = old.get("quarantined")
    if not isinstance(quarantined, list):
        quarantined = []
    quarantined = [v for v in quarantined
                   if isinstance(v, str) and SEMVER_RE.fullmatch(v) and v != version]
    if old and raw is not None:
        write_bytes_atomic(os.path.join(data, "current.json.bak"), raw, 0o600)
    write_json_atomic(pointer, {"schema": 1, "current": version, "previous": previous,
                                "pending": None, "staged": None, "trial": None,
                                "quarantined": quarantined})


def main(argv):
    flags = set(argv)
    unknown = flags - {"--reinstall", "--no-desktop"}
    if unknown:
        sys.stderr.write("usage: install.sh [--reinstall] [--no-desktop]\n")
        raise SystemExit(2)
    try:
        with open(os.path.join(HERE, "manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        target, wheels = manifest["target"], manifest["wheels"]
    except (OSError, ValueError, KeyError) as e:
        fail(EXIT_VALIDATION, "not a managed neutralino-python package: %s" % (e,))
    app_id, version, name = read_app(manifest)
    check_interpreter(target)
    check_platform(target, wheels)
    verify_checksums()
    icon = read_icon(manifest)
    paths = app_paths(app_id)
    check_launcher_slot(paths, app_id)
    if "--no-desktop" not in flags:
        check_desktop_slot(paths, app_id)
    data = paths["data"]
    fd = lock(data)
    running = None
    try:
        versions = os.path.join(data, "versions")
        os.makedirs(versions, mode=0o700, exist_ok=True)
        final = os.path.join(versions, version)
        if os.path.lexists(final) and "--reinstall" not in flags:
            print("%s %s is already installed in %s (use --reinstall to replace it)"
                  % (name, version, final))
        else:
            if os.path.lexists(final):
                # replacing a version tree: never under a running app, which
                # may be running exactly this version
                running = not_running(data, app_id, "reinstall")
            stage = tempfile.mkdtemp(prefix=".staging-%s-" % version, dir=versions)
            try:
                home = os.path.join(stage, "v")
                copy_bundle(home)
                make_venv(home, wheels)
                old = None
                if os.path.lexists(final):
                    old = os.path.join(stage, "old")
                    os.rename(final, old)
                try:
                    os.rename(home, final)
                except OSError:
                    if old is not None:
                        os.rename(old, final)
                    raise
            finally:
                shutil.rmtree(stage, ignore_errors=True)
        pointer = os.path.join(data, "current.json")
        write_pointer(data, pointer, version)
        write_update_launcher(data)
        launcher = write_launcher(paths, app_id)
        desktop = icon_path = None
        if "--no-desktop" not in flags:
            if icon is not None:
                icon_path = os.path.join(data, MENU_ICON)
                write_bytes_atomic(icon_path, icon, 0o644)
            elif os.path.lexists(os.path.join(data, MENU_ICON)):
                remove_path(os.path.join(data, MENU_ICON))  # from an older install
            desktop = write_desktop(paths, app_id, name, launcher, icon_path)
        shutil.copy2(os.path.join(HERE, "uninstall.py"), os.path.join(data, "uninstall.py"))
        record = {"app_id": app_id, "launcher": launcher, "desktop": desktop}
        write_json_atomic(os.path.join(data, "install.json"), record)
    finally:
        os.close(fd)
        if running is not None:
            os.close(running)
    print("installed %s %s" % (name, version))
    print("  files:     %s" % (final,))
    print("  pointer:   %s" % (pointer,))
    print("  launcher:  %s" % (launcher,))
    if desktop:
        print("  menu:      %s" % (desktop,))
    if icon_path:
        print("  icon:      %s" % (icon_path,))
    print("  uninstall: python3 %s [--purge]" % (os.path.join(data, "uninstall.py"),))
    if paths["bin"] not in os.environ.get("PATH", "").split(os.pathsep):
        print("  note: %s is not on PATH" % (paths["bin"],))


if __name__ == "__main__":
    main(sys.argv[1:])
"""
)

UNINSTALL_PY = (
    '''"""Uninstaller generated by neutralino-python (fixed text, same in every bundle).

    uninstall.py [--purge]

Removes the installed versions, current.json, the launcher and the desktop
entry of one app. Its data, settings, cache and logs stay unless --purge.
"""
'''
    + _COMMON_PY
    + r"""

def find_app():
    here = os.path.dirname(os.path.abspath(__file__))
    rec = os.path.join(here, "install.json")
    if os.path.isfile(rec):  # the copy kept in <data>/<app-id>/
        with open(rec, encoding="utf-8") as f:
            app_id = json.load(f).get("app_id")
        if isinstance(app_id, str) and ID_RE.fullmatch(app_id) and ".." not in app_id:
            return app_id
    try:  # the copy in the bundle
        with open(os.path.join(here, "manifest.json"), encoding="utf-8") as f:
            return read_app(json.load(f))[0]
    except (OSError, ValueError):
        fail(EXIT_VALIDATION, "cannot tell which app to uninstall (no install.json/manifest.json)")


def main(argv):
    if set(argv) - {"--purge"}:
        sys.stderr.write("usage: uninstall.py [--purge]\n")
        raise SystemExit(2)
    purge = "--purge" in argv
    app_id = find_app()
    paths = app_paths(app_id)
    data = paths["data"]
    removed = []
    running = fd = None
    installed = os.path.isdir(data) and not os.path.islink(data)
    if installed:
        # both locks before anything is removed: not while the app runs, not
        # during another installation or update
        running = not_running(data, app_id, "uninstall")
        fd = lock(data)
    launcher = os.path.join(paths["bin"], app_id)
    if ours(launcher, MARKER) and remove_path(launcher):
        removed.append(launcher)
    desktop = os.path.join(paths["applications"], app_id + ".desktop")
    if ours(desktop, DESKTOP_MARKER + app_id):
        if remove_path(desktop):
            removed.append(desktop)
    if fd is not None:
        try:
            for name in MANAGED_NAMES:
                path = os.path.join(data, name)
                if name != "install.lock" and remove_path(path):
                    removed.append(path)
        finally:
            os.close(fd)
            if running is not None:
                os.close(running)
        lock_file = os.path.join(data, "install.lock")
        if remove_path(lock_file):
            removed.append(lock_file)
    kept = []
    home = os.path.realpath(os.path.expanduser("~"))
    for kind in ("data", "config", "cache", "state"):
        path = paths[kind]
        if not os.path.lexists(path):
            continue
        real = os.path.realpath(path)
        if purge and (real == home or real.count(os.sep) < 2 or home.startswith(real + os.sep)):
            fail(EXIT_VALIDATION, "refusing to purge %s (not an application folder)" % (path,))
        if purge:
            remove_path(path)
            removed.append(path)
        elif kind != "data" or os.listdir(path):
            kept.append(path)
        else:
            os.rmdir(path)
    for path in removed:
        print("removed  %s" % (path,))
    for path in kept:
        print("kept     %s (use --purge to remove the app's data and settings)" % (path,))


if __name__ == "__main__":
    main(sys.argv[1:])
"""
)
