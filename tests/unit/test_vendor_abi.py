"""F00 decision: compiled payloads per Python ABI (``vendor-abi/<tag>``) in a
portable build. Synthetic wheels (fake ``.pyd``/``.so``, METADATA, RECORD,
licence, top_level.txt) built in tmp_path; no network."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import textwrap
import zipfile
from pathlib import Path
from typing import Any

import pytest

from neutralino import cli, devtools
from neutralino.development import managed, packaging
from neutralino.devtools import build
from neutralino.errors import UnsupportedError, ValidationError
from tests.support import native

OWN = packaging.interpreter_abi_tag()
MINOR = sys.version_info[1]
OWN_PLAT = OWN.split("-", 1)[1]
# Another tag the build can carry (never this interpreter's).
OTHER = "cp311-win_amd64" if OWN != "cp311-win_amd64" else "cp312-win_amd64"


@pytest.fixture
def rt(tmp_path: Path) -> Path:
    binary = native.binary_path()
    if binary is None:
        pytest.skip("pinned runtime binary missing")
    path = tmp_path / "rt" / binary.name
    path.parent.mkdir()
    path.write_bytes(binary.read_bytes())
    path.chmod(0o700)
    return path


def _digest(data: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")


def make_abi_wheel(
    dest: Path,
    abi_tag: str,
    *,
    name: str = "fastpty",
    version: str = "1.0",
    wheel_tag: str | None = None,
    licence: bool = True,
    top_level: bool = True,
    tamper: bool = False,
    extra: dict[str, bytes] | None = None,
) -> Path:
    """A wheel with a compiled module for ``abi_tag`` (``cp3Y-<platform>``)."""
    py, plat = abi_tag.split("-", 1)
    tag = wheel_tag or f"{py}-{py}-{plat}"
    ext = ".pyd" if plat.startswith("win") else ".so"
    info = f"{name}-{version}.dist-info"
    files: dict[str, bytes] = {
        f"{name}/__init__.py": f"BUILT_FOR = {abi_tag!r}\n".encode(),
        f"{name}/_native{ext}": b"MZ fake compiled module for " + abi_tag.encode(),
        f"{info}/METADATA": (
            f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\nLicense-Expression: MIT\n"
        ).encode(),
        f"{info}/WHEEL": f"Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: {tag}\n".encode(),
        **(extra or {}),
    }
    if licence:
        files[f"{info}/licenses/LICENSE"] = b"MIT licence text\n"
    if top_level:
        files[f"{info}/top_level.txt"] = f"{name}\n".encode()
    record = [
        f"{n},sha256={_digest(b'other bytes' if tamper and n.endswith(ext) else data)},{len(data)}"
        for n, data in files.items()
    ]
    record.append(f"{info}/RECORD,,")
    files[f"{info}/RECORD"] = ("\n".join(record) + "\n").encode()
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / f"{name}-{version}-{tag}.whl"
    with zipfile.ZipFile(path, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    return path


APP = textwrap.dedent(
    """\
    import json, os, sys
    import fastpty
    with open(os.environ["RESULT_FILE"], "w") as f:
        json.dump({"file": fastpty.__file__, "built_for": fastpty.BUILT_FOR,
                   "path": sys.path[:3]}, f)
    """
)


def _project(root: Path, app: str = APP) -> Path:
    proj = root / "proj"
    (proj / "frontend").mkdir(parents=True)
    (proj / "app.py").write_text(app)
    (proj / "neutralino.config.json").write_text("{}")
    (proj / "frontend" / "index.html").write_text("<p>hi</p>")
    return proj


def _boot(out: Path, tmp_path: Path) -> tuple[subprocess.CompletedProcess[str], Path]:
    result = tmp_path / "result.json"
    env = dict(os.environ, RESULT_FILE=str(result))
    r = subprocess.run(
        [sys.executable, "-I", str(out / "boot.py")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return r, result


# ------------------------------------------------------------- the build
def test_two_tags_give_two_folders_the_right_wheels_and_the_manifest(
    tmp_path: Path, rt: Path
) -> None:
    house = tmp_path / "wheels"
    own = make_abi_wheel(house, OWN)
    other = make_abi_wheel(house, OTHER)
    make_abi_wheel(house, "cp313-macosx_11_0_arm64")  # fits neither tag
    make_abi_wheel(house, OWN, name="unrelated")  # not requested
    proj = _project(tmp_path)
    result = build(
        proj,
        runtime_path=rt,
        out=tmp_path / "out",
        abi_payloads=["fastpty==1.0"],
        abi_tags=[OWN, OTHER],
        wheelhouse=house,
    )
    out = result.out
    abi_root = out / "vendor-abi"
    assert sorted(p.name for p in abi_root.iterdir()) == sorted([OWN, OTHER])
    for tag, wheel in ((OWN, own), (OTHER, other)):
        d = abi_root / tag
        assert (d / "fastpty" / "__init__.py").read_text() == f"BUILT_FOR = {tag!r}\n"
        assert (d / "fastpty-1.0.dist-info" / "licenses" / "LICENSE").is_file()
        assert not (d / "unrelated").exists()
        entry = result.manifest["abi_payloads"][tag]
        assert entry == [
            {
                "name": "fastpty",
                "version": "1.0",
                "wheel": wheel.name,
                "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
            }
        ]
    on_disk = json.loads((out / "manifest.json").read_text())
    assert on_disk["abi_payloads"] == result.manifest["abi_payloads"]
    listed = {line.split("  ", 1)[1] for line in (out / "checksums.txt").read_text().splitlines()}
    assert f"vendor-abi/{OTHER}/fastpty/_native.pyd" in listed
    # the payload is not part of vendor/ and not of the pure-Python inventory
    assert not (out / "vendor" / "fastpty").exists()
    assert "fastpty" not in result.manifest["vendored"]


def test_the_best_wheel_for_a_tag_is_chosen(tmp_path: Path, rt: Path) -> None:
    house = tmp_path / "wheels"
    py = f"cp3{MINOR}"
    make_abi_wheel(house, OWN, wheel_tag=f"cp311-abi3-{OWN_PLAT}")
    exact = make_abi_wheel(house, OWN)
    result = build(
        _project(tmp_path),
        runtime_path=rt,
        out=tmp_path / "out",
        abi_payloads=["fastpty==1.0"],
        wheelhouse=house,
    )
    assert result.manifest["abi_payloads"] == {
        OWN: [
            {
                "name": "fastpty",
                "version": "1.0",
                "wheel": exact.name,
                "sha256": hashlib.sha256(exact.read_bytes()).hexdigest(),
            }
        ]
    }
    assert exact.name.startswith(f"fastpty-1.0-{py}-{py}-")


@pytest.mark.parametrize(
    ("kind", "needle"),
    [
        ("bad-hash", r"_native\.(pyd|so) does not match its RECORD hash"),
        ("no-licence", r"no licence file in fastpty-1\.0\.dist-info"),
        ("no-wheel", rf"fastpty==1\.0: no wheel for --abi-tag {OTHER}"),
        ("unsafe-path", r"unsafe path '\.\./evil\.py'"),
        ("sdk-clash", r"clashes with the SDK \(neutralino\)"),
    ],
)
def test_bad_payloads_are_refused(tmp_path: Path, rt: Path, kind: str, needle: str) -> None:
    house = tmp_path / "wheels"
    tags = [OWN]
    if kind == "bad-hash":
        make_abi_wheel(house, OWN, tamper=True)
    elif kind == "no-licence":
        make_abi_wheel(house, OWN, licence=False)
    elif kind == "no-wheel":
        make_abi_wheel(house, OWN)
        tags = [OWN, OTHER]
    elif kind == "unsafe-path":
        make_abi_wheel(house, OWN, extra={"../evil.py": b"x = 1\n"})
    else:
        make_abi_wheel(house, OWN, extra={"neutralino/__init__.py": b""})
    out = tmp_path / "out"
    with pytest.raises(ValidationError, match=needle):
        build(
            _project(tmp_path),
            runtime_path=rt,
            out=out,
            abi_payloads=["fastpty==1.0"],
            abi_tags=tags,
            wheelhouse=house,
        )
    assert not out.exists()


@pytest.mark.parametrize(
    "req",
    ["fastpty", "fastpty>=1.0", "fastpty~=1.0", "fastpty[x]==1.0", "fastpty===1.0",
     "fastpty==1.0; sys_platform == 'win32'", "./fastpty-1.0.whl", "fastpty @ https://x.test/f.whl"],
)  # fmt: skip
def test_a_payload_must_be_an_exact_pin(tmp_path: Path, rt: Path, req: str) -> None:
    with pytest.raises(ValidationError, match=r"expected an exact pin NAME==VERSION"):
        build(
            _project(tmp_path),
            runtime_path=rt,
            out=tmp_path / "out",
            abi_payloads=[req],
            wheelhouse=tmp_path,
        )


@pytest.mark.parametrize("tag", ["cp310-win_amd64", "py3-none-any", "cp313", "CP313-WIN_AMD64"])
def test_an_abi_tag_is_validated(tmp_path: Path, rt: Path, tag: str) -> None:
    with pytest.raises(ValidationError, match=r"--abi-tag .*expected cp3Y-<platform>"):
        build(
            _project(tmp_path),
            runtime_path=rt,
            out=tmp_path / "out",
            abi_payloads=["fastpty==1.0"],
            abi_tags=[tag],
            wheelhouse=tmp_path,
        )


# ------------------------------------------------------------- boot.py
def test_boot_puts_its_own_payload_after_vendor_and_imports_from_it(
    tmp_path: Path, rt: Path
) -> None:
    house = tmp_path / "wheels"
    make_abi_wheel(house, OWN)
    make_abi_wheel(house, OTHER)
    out = build(
        _project(tmp_path),
        runtime_path=rt,
        out=tmp_path / "out",
        abi_payloads=["fastpty==1.0"],
        abi_tags=[OTHER, OWN],
        wheelhouse=house,
    ).out
    r, result = _boot(out, tmp_path)
    assert r.returncode == 0, r.stderr
    seen = json.loads(result.read_text())
    own_dir = os.path.realpath(out / "vendor-abi" / OWN)
    assert seen["built_for"] == OWN
    assert os.path.realpath(seen["file"]).startswith(own_dir + os.sep)
    assert [os.path.realpath(p) for p in seen["path"][:2]] == [
        os.path.realpath(out / "vendor"),
        own_dir,
    ]
    assert os.path.realpath(seen["path"][2]) == os.path.realpath(out / "app")


def test_boot_refuses_an_interpreter_the_build_has_no_payload_for(tmp_path: Path, rt: Path) -> None:
    house = tmp_path / "wheels"
    make_abi_wheel(house, OTHER)
    out = build(
        _project(tmp_path),
        runtime_path=rt,
        out=tmp_path / "out",
        abi_payloads=["fastpty==1.0"],
        abi_tags=[OTHER],
        wheelhouse=house,
    ).out
    r, result = _boot(out, tmp_path)
    assert r.returncode == 1
    assert (
        f"this build has no compiled payload for {OWN}; it carries: {OTHER}; "
        f"rebuild with --abi-tag {OWN}"
    ) in r.stderr
    assert not result.exists()


def test_boot_without_vendor_abi_behaves_as_before(tmp_path: Path, rt: Path) -> None:
    app = textwrap.dedent(
        """\
        import json, os, sys
        with open(os.environ["RESULT_FILE"], "w") as f:
            json.dump(sys.path[:2], f)
        """
    )
    out = build(_project(tmp_path, app), runtime_path=rt, out=tmp_path / "out").out
    assert not (out / "vendor-abi").exists()
    assert "abi_payloads" not in json.loads((out / "manifest.json").read_text())
    r, result = _boot(out, tmp_path)
    assert r.returncode == 0, r.stderr
    assert [os.path.realpath(p) for p in json.loads(result.read_text())] == [
        os.path.realpath(out / "vendor"),
        os.path.realpath(out / "app"),
    ]


def test_a_build_made_with_the_old_boot_text_is_still_replaced(tmp_path: Path, rt: Path) -> None:
    out = build(_project(tmp_path, "print('hi')\n"), runtime_path=rt, out=tmp_path / "out").out
    old = '"""Bootstrap generated by neutralino-python (fixed text, same in every build)."""\n'
    (out / "boot.py").write_text(old + "import sys\nsys.path[:0] = ['vendor']\n")
    assert packaging._is_previous_build(out)  # pyright: ignore[reportPrivateUsage]
    house = tmp_path / "wheels"
    make_abi_wheel(house, OWN)
    rebuilt = build(
        _project(tmp_path / "again"),
        runtime_path=rt,
        out=out,
        abi_payloads=["fastpty==1.0"],
        wheelhouse=house,
    ).out
    assert (rebuilt / "boot.py").read_text() == packaging._BOOT_PY  # pyright: ignore[reportPrivateUsage]
    assert (rebuilt / "vendor-abi" / OWN / "fastpty").is_dir()


# ------------------------------------------------------- import check
def test_payload_modules_count_as_provided_but_others_still_fail(tmp_path: Path, rt: Path) -> None:
    house = tmp_path / "wheels"
    make_abi_wheel(house, OWN, top_level=False)  # modules derived from RECORD
    proj = _project(tmp_path, "import fastpty\nimport missing_mod_xyz\n")
    with pytest.raises(ValidationError) as ei:
        build(
            proj,
            runtime_path=rt,
            out=tmp_path / "out",
            abi_payloads=["fastpty==1.0"],
            wheelhouse=house,
        )
    assert "missing_mod_xyz (app.py:2)" in str(ei.value)
    assert "fastpty (" not in str(ei.value)
    (proj / "app.py").write_text("import fastpty\n")
    assert build(
        proj, runtime_path=rt, out=tmp_path / "out", abi_payloads=["fastpty==1.0"], wheelhouse=house
    )
    # without the payload the same import fails the build
    with pytest.raises(ValidationError, match=r"fastpty \(app.py:1\)"):
        build(proj, runtime_path=rt, out=tmp_path / "out2")


def test_vendor_still_refuses_compiled_distributions(
    tmp_path: Path, rt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    info = site / "fastthing-1.0.dist-info"
    info.mkdir(parents=True)
    (site / "fastthing").mkdir()
    files = {"fastthing/__init__.py": b"", "fastthing/_speed.pyd": b"MZ"}
    record = []
    for rel, data in files.items():
        (site / rel).write_bytes(data)
        record.append(f"{rel},sha256={_digest(data)},{len(data)}")
    (info / "METADATA").write_text("Metadata-Version: 2.4\nName: fastthing\nVersion: 1.0\n")
    (info / "RECORD").write_text("\n".join([*record, f"{info.name}/RECORD,,"]) + "\n")
    monkeypatch.syspath_prepend(str(site))
    house = tmp_path / "wheels"
    make_abi_wheel(house, OWN)
    with pytest.raises(ValidationError, match=r"--vendor fastthing: .*compiled extensions"):
        build(
            _project(tmp_path, "import fastthing, fastpty\n"),
            runtime_path=rt,
            out=tmp_path / "out",
            vendor=["fastthing"],
            abi_payloads=["fastpty==1.0"],
            wheelhouse=house,
        )


# ------------------------------------------------------- pip download
def test_without_a_wheelhouse_wheels_are_pip_downloaded_per_tag(
    tmp_path: Path, rt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "index"
    make_abi_wheel(source, OWN)
    make_abi_wheel(source, OTHER)
    calls = tmp_path / "calls.jsonl"
    fake_pip = tmp_path / "fake_pip.py"
    fake_pip.write_text(
        textwrap.dedent(
            f"""\
            import json, shutil, sys
            from pathlib import Path
            argv = sys.argv[1:]
            with open({str(calls)!r}, "a") as f:
                f.write(json.dumps(argv) + "\\n")
            dest = Path(argv[argv.index("--dest") + 1])
            plat = argv[argv.index("--platform") + 1]
            for w in Path({str(source)!r}).glob("*.whl"):
                if w.name.endswith(plat + ".whl"):
                    shutil.copy(w, dest / w.name)
            """
        )
    )
    monkeypatch.setattr(managed, "_find_pip", lambda target, scratch: [sys.executable, str(fake_pip)])  # fmt: skip
    monkeypatch.setenv("PIP_INDEX_URL", "https://example.test/simple")
    result = build(
        _project(tmp_path),
        runtime_path=rt,
        out=tmp_path / "out",
        abi_payloads=["fastpty==1.0"],
        abi_tags=[OWN, OTHER],
    )
    assert set(result.manifest["abi_payloads"]) == {OWN, OTHER}
    argvs = [json.loads(line) for line in calls.read_text().splitlines()]
    assert len(argvs) == 2
    for argv, (tag, minor) in zip(argvs, ((OWN, MINOR), (OTHER, int(OTHER[3:5]))), strict=True):
        plat = tag.split("-", 1)[1]
        assert argv[:2] == ["download", "--no-deps"]
        assert "--only-binary=:all:" in argv
        for flag, value in (
            ("--implementation", "cp"),
            ("--python-version", f"3.{minor}"),
            ("--platform", plat),
        ):
            assert argv[argv.index(flag) + 1] == value
        abis = [argv[i + 1] for i, a in enumerate(argv) if a == "--abi"]
        assert abis == [f"cp3{minor}", "abi3", "none"]
        assert argv[-1] == "fastpty==1.0"


def test_a_failed_download_names_the_tag(
    tmp_path: Path, rt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_pip = tmp_path / "fail_pip.py"
    fake_pip.write_text("import sys\nsys.stderr.write('No matching distribution')\nsys.exit(1)\n")
    monkeypatch.setattr(managed, "_find_pip", lambda target, scratch: [sys.executable, str(fake_pip)])  # fmt: skip
    with pytest.raises(ValidationError, match=rf"fastpty==1\.0 for {OTHER} failed.*No matching"):
        build(
            _project(tmp_path),
            runtime_path=rt,
            out=tmp_path / "out",
            abi_payloads=["fastpty==1.0"],
            abi_tags=[OTHER],
        )


@pytest.mark.parametrize(("windows", "rel"), [(False, "bin/python"), (True, "Scripts/python.exe")])
def test_venv_python_follows_the_platform_layout(windows: bool, rel: str) -> None:
    # Found on Windows (F02A lab): the bootstrapped venv was looked for in bin/.
    assert managed._venv_python(Path("v"), windows=windows) == Path("v") / rel


def test_a_pip_is_bootstrapped_with_ensurepip_when_none_is_installed(tmp_path: Path) -> None:
    """Real venv + ensurepip, no network: the returned pip runs. An interpreter
    without ensurepip (Debian's python3 without python3-venv) is refused."""
    if importlib.util.find_spec("ensurepip") is None:
        with pytest.raises(UnsupportedError, match="ensurepip"):
            managed._bootstrap_pip([sys.executable], tmp_path)
        return
    pip = managed._bootstrap_pip([sys.executable], tmp_path)
    run = subprocess.run(
        [*pip, "--version"], capture_output=True, encoding="utf-8", errors="replace", check=False
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.startswith("pip ") and str(tmp_path) in pip[0]


# ---------------------------------------------------------------- CLI
@pytest.mark.parametrize(
    "argv",
    [
        ["--mode", "managed", "--abi-payload", "pywinpty==3.1.2"],
        ["--mode", "managed", "--abi-tag", "cp313-win_amd64"],
        ["--abi-tag", "cp313-win_amd64"],
        ["--wheelhouse", "w"],
    ],
)
def test_cli_usage_errors(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as ei:
        cli.main(["build", *argv])
    assert ei.value.code == cli.EXIT_USAGE


def test_cli_passes_payload_options(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_build(project: Path, **kw: Any) -> devtools.BuildResult:
        seen.update(kw)
        return devtools.BuildResult(Path("x"), 0, {})

    monkeypatch.setattr(packaging, "build", fake_build)
    argv = ["build", "--abi-payload", "pywinpty==3.1.2", "--abi-tag", "cp313-win_amd64"]
    assert cli.main([*argv, "--abi-tag", "cp311-win_amd64", "--wheelhouse", "w"]) == 0
    assert seen["abi_payloads"] == ["pywinpty==3.1.2"]
    assert seen["abi_tags"] == ["cp313-win_amd64", "cp311-win_amd64"]
    assert seen["wheelhouse"] == Path("w")
    assert cli.main(["build"]) == 0
    assert seen["abi_payloads"] == [] and seen["abi_tags"] == [] and seen["wheelhouse"] is None


def test_a_bad_pin_on_the_cli_is_a_validation_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proj = _project(tmp_path, "print('hi')\n")
    code = cli.main(["build", "--project", str(proj), "--abi-payload", "pywinpty>=3"])
    assert code == cli.EXIT_VALIDATION
    assert "expected an exact pin NAME==VERSION" in capsys.readouterr().err
