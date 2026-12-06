"""F05-01: static function discovery (``development/discovery.py``).

Discovery reads source text only: the fixtures with import side effects
prove nothing of the module runs. Signature edge cases, literal and
non-literal defaults, async/generator kinds, Literal/Enum/dataclass
structure, diagnostics, overrides and staleness."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from neutralino.development import design
from neutralino.development.design import validate_design
from neutralino.development.discovery import (
    discover,
    discover_source,
    fingerprint,
    inspect_dynamic,
    merge_descriptor,
    stale,
)
from neutralino.errors import ValidationError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "functions"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project with the fixtures under ``app/`` (a copy: tests may edit)."""
    (tmp_path / "app").mkdir()
    for name in ("side_effects.py", "signatures.py"):
        shutil.copy(FIXTURES / name, tmp_path / "app" / name)
    shutil.copy(FIXTURES / "broken.txt", tmp_path / "app" / "broken.py")
    return tmp_path


def by_name(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f["callable"]: f for f in result["functions"]}


def params(fn: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["name"]: p for p in fn["parameters"]}


def codes(result: dict[str, Any]) -> list[tuple[str, int]]:
    return [(d["code"], d["line"]) for d in result["diagnostics"]]


def test_discovery_never_imports_or_runs_the_module(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "marker"
    monkeypatch.setenv("F05_IMPORT_MARKER", str(marker))
    monkeypatch.setenv("F05_EXIT_ON_IMPORT", "1")
    before = set(sys.modules)
    result = discover(project, "app/side_effects.py")
    assert sorted(by_name(result)) == ["greet", "register", "total"]
    assert not marker.exists() and not Path(f"{marker}.decorator").exists()
    assert not {m for m in set(sys.modules) - before if "side_effects" in m}
    greet = by_name(result)["greet"]
    assert greet["module"] == "app.side_effects"
    assert greet["origin"] == {"path": "app/side_effects.py", "line": 27}
    assert greet["description"] == "Greet someone."
    assert ("DECORATED", 27) in codes(result)
    assert params(greet)["times"] == {
        "name": "times",
        "kind": "positional_or_keyword",
        "type": "int",
        "required": False,
        "default_known": True,
        "default": 1,
    }


def test_parameter_kinds_and_defaults(project: Path) -> None:
    fns = by_name(discover(project, "app/signatures.py"))
    pos = fns["positional"]
    assert [(p["name"], p["kind"], p["required"]) for p in pos["parameters"]] == [
        ("a", "positional_only", True),
        ("b", "positional_only", False),
        ("c", "positional_or_keyword", False),
        ("d", "keyword_only", False),
    ]
    assert params(pos)["b"]["default"] == "x" and params(pos)["c"]["default"] == 1.5
    var = fns["variadic"]["parameters"]
    assert [(p["name"], p["kind"], p["type"], p["required"]) for p in var] == [
        ("args", "var_positional", "int", False),
        ("kw", "var_keyword", "str", False),
    ]
    d = params(fns["defaults"])
    # a name, a call and inf are not literals; a tuple becomes a list
    assert d["limit"]["default_known"] is False and "default" not in d["limit"]
    assert d["when"] == {
        "name": "when",
        "kind": "positional_or_keyword",
        "type": "object",
        "required": False,
        "default_known": True,
        "default": None,
    }
    assert d["items"]["default"] == [1, 2]
    assert d["mapping"]["default"] == {"a": 1}
    assert d["neg"]["default"] == -3
    assert d["big"]["default_known"] is False


def test_execution_kinds(project: Path) -> None:
    fns = by_name(discover(project, "app/signatures.py"))
    assert fns["fetch"]["execution"] == "async"
    assert fns["stream"]["execution"] == "async_generator"
    assert fns["counter"]["execution"] == "generator"
    # a yield inside a nested function does not make the outer one a generator
    assert fns["lines"]["execution"] == "sync"
    assert fns["positional"]["execution"] == "sync"
    assert fns["fetch"]["returns"] == "bytes"
    assert fns["stream"]["returns"] == "AsyncIterator[str]"


def test_literal_enum_and_dataclass_structure(project: Path) -> None:
    result = discover(project, "app/signatures.py")
    a = params(by_name(result)["annotated"])
    assert a["mode"]["constraints"] == {"options": ["fast", "slow"]}
    assert "structure" not in a["mode"]
    assert a["color"]["structure"] == "enum"
    assert a["color"]["constraints"] == {"options": ["red", "green"]}
    assert a["level"]["structure"] == "enum" and a["level"]["type"] == "Level | None"
    assert a["level"]["constraints"] == {"options": [1, 2]}
    assert "structure" not in a["auto"]  # auto(): values are not known statically
    assert any(d["code"] == "UNRESOLVED_ENUM" for d in result["diagnostics"])
    assert a["options"]["structure"] == "dataclass"
    assert a["options"]["fields"] == [
        {"name": "root", "type": "str", "required": True},
        {"name": "depth", "type": "int", "required": False, "default_known": True, "default": 2},
        {"name": "tags", "type": "list[str]", "required": False, "default_known": False},
    ]
    # a string annotation is kept as its text, never evaluated
    assert a["later"]["type"] == "Color" and a["later"]["structure"] == "enum"
    assert a["missing"]["type"] == "" and a["missing"]["required"] is True
    assert a["where"]["type"] == "Path" and "intent" not in a["where"]
    assert any(d["code"] == "PATH_INTENT" for d in result["diagnostics"])


def test_records_list_the_dataclass_fields_of_the_module(project: Path) -> None:
    result = discover(project, "app/signatures.py")
    assert result["records"] == {"Options": ["root", "depth", "tags"]}


def test_a_quickgui_reference_is_discovered_as_the_file_it_names(
    project: Path, tmp_path: Path
) -> None:
    """A Quick GUI shim names the user's file (relative to the shim);
    discovery reads that file, never the shim, and never runs either."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    shutil.copy(FIXTURES / "side_effects.py", elsewhere / "tool.py")
    shim = project / "app" / "tool.py"
    shim.write_text(
        '"""shim"""\n\nQUICKGUI_SOURCE = "../elsewhere/tool.py"\n\ndef _load() -> None: ...\n',
        "utf-8",
    )
    result = discover(project, "app/tool.py")
    fns = by_name(result)
    assert sorted(fns) == ["greet", "register", "total"]
    assert result["module"] == "app.tool" and fns["greet"]["module"] == "app.tool"
    assert fns["greet"]["origin"]["path"] == "app/tool.py"
    assert result["reference"] == str((elsewhere / "tool.py").resolve())
    doc = design.new_design(title="x")
    doc["functions"] = result["functions"]
    assert stale(doc, project) == []
    (elsewhere / "tool.py").write_text("def greet() -> None: ...\n", "utf-8")
    assert sorted((d["function"], d["code"]) for d in stale(doc, project)) == [
        ("greet", "STALE_FUNCTION"),
        ("register", "MISSING_FUNCTION"),
        ("total", "MISSING_FUNCTION"),
    ]
    shim.write_text('QUICKGUI_SOURCE = "../elsewhere/gone.py"\n', "utf-8")
    with pytest.raises(ValidationError, match=r"gone\.py"):
        discover(project, "app/tool.py")


def test_diagnostics_for_what_is_not_discovered(project: Path) -> None:
    result = discover(project, "app/signatures.py")
    fns = by_name(result)
    found = {d["code"] for d in result["diagnostics"]}
    assert {"STAR_IMPORT", "METHOD", "NOT_TOP_LEVEL", "PRIVATE", "REDEFINED"} <= found
    assert "run" not in fns and "_private" not in fns and "conditional" not in fns
    assert [p["name"] for p in fns["twice"]["parameters"]] == ["x"]  # the last one wins


def test_syntax_error_is_reported_with_its_line(project: Path) -> None:
    result = discover(project, "app/broken.py")
    assert result["functions"] == []
    assert [(d["code"], d["line"], d["severity"]) for d in result["diagnostics"]] == [
        ("SYNTAX_ERROR", 4, "error")
    ]


@pytest.mark.parametrize(
    ("target", "message"),
    [
        ("../outside.py", "inside the project"),
        ("/etc/passwd.py", "relative"),
        ("app/missing.py", "does not exist"),
        ("app/side_effects.txt", "not a .py file"),
    ],
)
def test_refused_targets(project: Path, target: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        discover(project, target)


def test_links_are_not_followed(project: Path, tmp_path: Path) -> None:
    outside = tmp_path.parent / f"{tmp_path.name}-outside.py"
    outside.write_text("def secret() -> None: ...\n", "utf-8")
    try:
        (project / "app" / "link.py").symlink_to(outside)
        with pytest.raises(ValidationError, match="symbolic link"):
            discover(project, "app/link.py")
    finally:
        outside.unlink()


def test_descriptors_validate_in_a_design(project: Path) -> None:
    doc = design.new_design(title="x")
    doc["functions"] = discover(project, "app/signatures.py")["functions"]
    doc["functions"] += discover(project, "app/side_effects.py")["functions"]
    problems = [d for d in validate_design(doc) if d.severity == "error"]
    assert problems == []


def test_not_importable_file_name_gets_a_module_name() -> None:
    from pathlib import PurePosixPath

    out = discover_source("def f() -> None: ...\n", PurePosixPath("my-tool.py"))
    assert out["module"] == "my_tool"
    assert [d["code"] for d in out["diagnostics"]] == ["MODULE_NAME"]


def test_fingerprint_follows_the_signature_not_the_body(project: Path) -> None:
    src = project / "app" / "side_effects.py"
    first = by_name(discover(project, "app/side_effects.py"))["total"]
    assert first["signature_fingerprint"] == fingerprint(first)
    src.write_text(src.read_text("utf-8").replace("return sum(values)", "return 0.0"), "utf-8")
    body = by_name(discover(project, "app/side_effects.py"))["total"]
    assert body["signature_fingerprint"] == first["signature_fingerprint"]
    assert body["source_digest"] != first["source_digest"]
    src.write_text(
        src.read_text("utf-8").replace("values: list[float]", "values: list[int]"), "utf-8"
    )
    sig = by_name(discover(project, "app/side_effects.py"))["total"]
    assert sig["signature_fingerprint"] != first["signature_fingerprint"]


def test_stale_and_missing(project: Path) -> None:
    doc = design.new_design(title="x")
    doc["functions"] = discover(project, "app/side_effects.py")["functions"]
    doc["functions"].append(
        {
            "id": "manual",
            "module": "x",
            "callable": "y",
            "execution": "sync",
            "parameters": [],
            "returns": "",
            "discovery": "manual",
        }
    )
    assert stale(doc, project) == []
    src = project / "app" / "side_effects.py"
    text = src.read_text("utf-8")
    src.write_text(
        text.replace("times: int = 1", "times: int = 2").replace("def total", "def summed"), "utf-8"
    )
    assert [(d["code"], d["function"], d["severity"]) for d in stale(doc, project)] == [
        ("STALE_FUNCTION", "greet", "warning"),
        ("MISSING_FUNCTION", "total", "warning"),
    ]
    src.unlink()
    assert [d["code"] for d in stale(doc, project)] == ["MISSING_FUNCTION"] * 3


def test_override_keeps_user_metadata_on_rediscovery(project: Path) -> None:
    fn = by_name(discover(project, "app/side_effects.py"))["greet"]
    edited = {**fn, "id": "hello", "override": True, "description": "Mine"}
    edited["parameters"] = [dict(p) for p in fn["parameters"]]
    edited["parameters"][0].update(intent="secret", widget="PasswordInput")
    edited["parameters"][1].update(constraints={"min": 1, "max": 5})
    again = by_name(discover(project, "app/side_effects.py", known=[edited]))["greet"]
    assert again["id"] == "hello" and again["override"] is True
    assert again["description"] == "Mine"
    assert params(again)["name"]["intent"] == "secret"
    assert params(again)["times"]["constraints"] == {"min": 1, "max": 5}
    # without override the rediscovered metadata wins
    plain = merge_descriptor({**edited, "override": False}, fn)
    assert plain["id"] == "hello" and "intent" not in plain["parameters"][0]


# ---------------------------------------------------------- dynamic inspection
@pytest.fixture
def dyn(project: Path) -> Path:
    for name in ("noisy.py", "slow_import.py"):
        shutil.copy(FIXTURES / name, project / "app" / name)
    return project


@pytest.mark.parametrize("approved", [False, None, "yes", 1])
def test_dynamic_inspection_needs_literal_approval(
    dyn: Path, approved: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "marker"
    monkeypatch.setenv("F05_IMPORT_MARKER", str(marker))
    with pytest.raises(ValidationError, match="approval"):
        inspect_dynamic(dyn, "app/side_effects.py", approved=approved, interpreter="current")
    assert not marker.exists()


def test_dynamic_inspection_runs_the_code_in_a_separate_process(
    dyn: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "marker"
    monkeypatch.setenv("F05_IMPORT_MARKER", str(marker))
    before = set(sys.modules)
    out = inspect_dynamic(dyn, "app/side_effects.py", approved=True, interpreter="current")
    assert marker.read_text("utf-8") == "imported\n"  # it ran, in the worker
    assert not {m for m in set(sys.modules) - before if "side_effects" in m}
    fns = by_name(out)
    assert sorted(fns) == ["greet", "register", "total"]
    greet = fns["greet"]
    static = by_name(discover(dyn, "app/side_effects.py"))["greet"]
    assert greet["discovery"] == "dynamic"
    assert greet["origin"] == static["origin"]
    assert greet["signature_fingerprint"] == static["signature_fingerprint"]
    assert params(greet)["times"]["default"] == 1
    assert [d["code"] for d in out["diagnostics"]] == ["DYNAMIC"]


def test_dynamic_inspection_resolves_types_and_ignores_module_output(dyn: Path) -> None:
    out = inspect_dynamic(dyn, "app/noisy.py", approved=True, interpreter="current")
    assert [d["code"] for d in out["diagnostics"]] == ["DYNAMIC"], out["diagnostics"]
    fns = by_name(out)
    assert sorted(fns) == ["configure", "logged", "made", "wrapped"]
    w = params(fns["wrapped"])
    assert w["path"]["type"] == "Path"
    assert w["mode"]["structure"] == "enum" and w["mode"]["constraints"] == {
        "options": ["fast", "slow"]
    }
    assert w["mode"]["default_known"] is False  # an Enum member is not JSON: never repr-ed
    assert w["kind"]["constraints"] == {"options": ["a", "b"]} and w["kind"]["default"] == "a"
    assert fns["wrapped"]["returns"] == "list[str]"
    assert fns["wrapped"]["description"].startswith("Wrapped by a decorator")
    c = params(fns["configure"])
    assert c["limit"]["type"] == "int | None"
    assert c["settings"]["structure"] == "dataclass"
    assert c["settings"]["fields"][1] == {
        "name": "depth",
        "type": "int",
        "required": False,
        "default_known": True,
        "default": 2,
    }
    # created at import time: no static source, a fingerprint of its own
    assert fns["made"]["origin"]["path"] == "app/noisy.py"
    doc = design.new_design(title="x")
    doc["functions"] = out["functions"]
    assert [d for d in validate_design(doc) if d.severity == "error"] == []


def _gone(pid: int) -> bool:
    status = Path(f"/proc/{pid}/status")
    try:
        text = status.read_text("utf-8")
    except FileNotFoundError:
        return True
    return "\nState:\tZ" in text  # a zombie is dead, waiting to be reaped


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_dynamic_inspection_times_out_and_kills_the_process_group(
    dyn: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    pid_file = tmp_path / "pids"
    monkeypatch.setenv("F05_PID_FILE", str(pid_file))
    started = time.monotonic()
    out = inspect_dynamic(
        dyn, "app/slow_import.py", approved=True, timeout=3, interpreter="current"
    )
    assert time.monotonic() - started < 15
    assert out["functions"] == []
    assert [(d["code"], d["severity"]) for d in out["diagnostics"]] == [("TIMEOUT", "error")]
    worker, child = map(int, pid_file.read_text("utf-8").split())
    deadline = time.monotonic() + 10
    while not (_gone(worker) and _gone(child)) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _gone(worker) and _gone(child)


def test_dynamic_inspection_reports_an_import_failure(
    dyn: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("F05_EXIT_ON_IMPORT", "1")
    out = inspect_dynamic(dyn, "app/side_effects.py", approved=True, interpreter="current")
    assert out["functions"] == []
    (d,) = out["diagnostics"]
    assert d["code"] == "IMPORT_FAILED" and "SystemExit" in d["message"]


def test_dynamic_inspection_reports_a_missing_interpreter(
    dyn: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(dyn / "no-bin"))
    out = inspect_dynamic(dyn, "app/side_effects.py", approved=True, interpreter="uv")
    assert [(d["code"], d["severity"]) for d in out["diagnostics"]] == [("WORKER_FAILED", "error")]
