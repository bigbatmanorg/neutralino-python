"""tools/close_coverage.py: rows close only on resolvable API plus real tests."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

import neutralino.ui as ui

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("close_coverage", REPO / "tools/close_coverage.py")
assert _spec and _spec.loader
cc: Any = importlib.util.module_from_spec(_spec)
sys.modules["close_coverage"] = cc
_spec.loader.exec_module(cc)

CONTRACTS = cc._contracts()  # pyright: ignore[reportPrivateUsage]


def _index(**funcs: str) -> Any:
    return cc.TestIndex(funcs=funcs)


def _row(*targets: str, rid: str = "core.buttons.button") -> dict[str, Any]:
    return {"id": rid, "targets": list(targets), "freeze_notes": ""}


def test_unknown_component_is_a_gap() -> None:
    res = cc.resolve_row(_row("ui.NoSuchThing"), ui, CONTRACTS, _index(), {})
    assert res.gaps == ["ui.NoSuchThing: not in public API"]


def test_component_needs_row_in_contract_sources() -> None:
    res = cc.resolve_row(
        _row("ui.Button", rid="core.misc.unrelated"),
        ui,
        CONTRACTS,
        _index(**{"tests/ui/test_x.py::test_b": "ui.Button('x', on_click=f)"}),
        {},
    )
    assert any("contract sources lack" in g for g in res.gaps)


def test_interactive_component_needs_native_behaviour_test() -> None:
    unit_only = _index(**{"tests/unit/ui/test_x.py::test_b": "ui.Button('x')"})
    res = cc.resolve_row(_row("ui.Button"), ui, CONTRACTS, unit_only, {})
    assert "ui.Button: interactive but no native behaviour test" in res.gaps
    native = _index(**{"tests/ui/test_x.py::test_b": "ui.Button('x', on_click=f)"})
    res = cc.resolve_row(_row("ui.Button"), ui, CONTRACTS, native, {})
    assert res.gaps == []
    assert "tests/ui/test_x.py::test_b" in res.tests


def test_prop_and_event_targets_need_declaration_and_test() -> None:
    idx = _index(**{"tests/ui/test_x.py::test_p": "ui.TextInput(debounce=200)"})
    ok = cc.resolve_row(_row("prop:TextInput.debounce"), ui, CONTRACTS, idx, {})
    assert ok.gaps == []
    bad = cc.resolve_row(_row("prop:TextInput.nope"), ui, CONTRACTS, idx, {})
    assert bad.gaps == ["prop:TextInput.nope: not declared"]
    untested = cc.resolve_row(_row("prop:TextInput.debounce"), ui, CONTRACTS, _index(), {})
    assert untested.gaps == ["prop:TextInput.debounce: no test references it"]


def test_native_namespace_targets_resolve_through_core_api() -> None:
    idx = _index(**{"tests/integration/test_x.py::test_o": "app.os.get_locale_info()"})
    ok = cc.resolve_row(_row("app.native.os.get_locale_info"), ui, CONTRACTS, idx, {})
    assert ok.gaps == []
    bad = cc.resolve_row(_row("app.native.os.nope"), ui, CONTRACTS, idx, {})
    assert bad.gaps == ["app.native.os.nope: not in public API"]


def test_renderer_internal_needs_justification() -> None:
    row = _row("renderer-internal", rid="hooks.x.y")
    assert cc.resolve_row(row, ui, CONTRACTS, _index(), {}).gaps == [
        "renderer-internal: no justification"
    ]
    res = cc.resolve_row(row, ui, CONTRACTS, _index(), {"hooks.x.y": {"notes": "React only"}})
    assert res.gaps == [] and res.internal_only


def test_recorded_test_must_still_exist() -> None:
    idx = _index(**{"tests/ui/test_x.py::test_b": ""})
    assert cc._test_exists("tests/ui/test_x.py::test_b[param]", idx)  # pyright: ignore[reportPrivateUsage]
    assert not cc._test_exists("tests/ui/test_x.py::test_gone", idx)  # pyright: ignore[reportPrivateUsage]


def test_package_and_rpc_context_targets_resolve_with_tests() -> None:
    idx = _index(
        **{
            "tests/ui/test_x.py::test_e": "with pytest.raises(neutralino.RpcError): ...",
            "tests/ui/test_x.py::test_p": "ctx.progress(current=1)",
        }
    )
    ok = cc.resolve_row(_row("neutralino.RpcError", "RpcContext.progress"), ui, CONTRACTS, idx, {})
    assert ok.gaps == []
    assert {"tests/ui/test_x.py::test_e", "tests/ui/test_x.py::test_p"} <= ok.tests
    bad = cc.resolve_row(_row("neutralino.NoSuch", "RpcContext.nope"), ui, CONTRACTS, idx, {})
    assert bad.gaps == [
        "neutralino.NoSuch: not in public API",
        "RpcContext.nope: not in public API",
    ]
    untested = cc.resolve_row(_row("RpcContext.cancelled"), ui, CONTRACTS, _index(), {})
    assert untested.gaps == ["RpcContext.cancelled: no test references it"]


def test_example_target_needs_a_test_that_loads_it() -> None:
    t = "examples/patterns/streaming.py"
    none = cc.resolve_row(_row(t), ui, CONTRACTS, _index(), {})
    assert none.gaps == [f"{t}: no test loads it"]
    idx = _index(**{"tests/ui/test_x.py::test_s": 'ex = load_example("streaming")'})
    ok = cc.resolve_row(_row(t), ui, CONTRACTS, idx, {})
    assert ok.gaps == [] and "tests/ui/test_x.py::test_s" in ok.tests
    missing = cc.resolve_row(_row("examples/nope.py"), ui, CONTRACTS, idx, {})
    assert missing.gaps == ["examples/nope.py: missing"]


def test_example_directory_target_needs_app_py_and_a_test_naming_its_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = "examples/workspace/calendar/"
    monkeypatch.setattr(cc, "REPO", tmp_path)
    (tmp_path / t).mkdir(parents=True)
    no_app = cc.resolve_row(_row(t), ui, CONTRACTS, _index(), {})
    assert no_app.gaps == [f"{t}: no app.py"]
    (tmp_path / t / "app.py").write_text("")
    # A bare quoted "calendar" is a component name too; it must not count.
    loose = _index(**{"tests/ui/test_x.py::test_c": 'ui.Calendar(id="calendar")'})
    assert cc.resolve_row(_row(t), ui, CONTRACTS, loose, {}).gaps == [f"{t}: no test loads it"]
    idx = _index(**{"tests/ui/test_x.py::test_w": 'app = load_workspace("workspace/calendar")'})
    ok = cc.resolve_row(_row(t), ui, CONTRACTS, idx, {})
    assert ok.gaps == [] and "tests/ui/test_x.py::test_w" in ok.tests


def test_core_application_namespaces_resolve_through_property_types() -> None:
    idx = _index(
        **{
            "tests/integration/test_x.py::test_f": "await app.filesystem.read_file(p)",
            "tests/integration/test_x.py::test_w": "await app.windows.create(url)",
            "tests/integration/test_x.py::test_r": "await app.resources_api.get_files()",
        }
    )
    targets = ("app.filesystem.read_file", "app.windows.create", "app.resources_api.get_files")
    ok = cc.resolve_row(_row(*targets), ui, CONTRACTS, idx, {})
    assert ok.gaps == []
    bad = cc.resolve_row(_row("app.filesystem.nope", "app.nope.x"), ui, CONTRACTS, idx, {})
    assert bad.gaps == ["app.filesystem.nope: not in public API", "app.nope.x: not in public API"]


def test_native_runtime_event_targets_need_inventory_entry_and_test() -> None:
    idx = _index(**{"tests/integration/test_x.py::test_e": 'await until_event("windowFocus")'})
    ok = cc.resolve_row(_row("event:windowFocus"), ui, CONTRACTS, idx, {})
    assert ok.gaps == [] and "tests/integration/test_x.py::test_e" in ok.tests
    assert cc.resolve_row(_row("event:windowBlur"), ui, CONTRACTS, idx, {}).gaps == [
        "event:windowBlur: no test references it"
    ]
    assert cc.resolve_row(_row("event:noSuchEvent"), ui, CONTRACTS, idx, {}).gaps == [
        "event:noSuchEvent: not a native runtime event (contracts/events.json)"
    ]


def test_asyncio_target_is_the_standard_library() -> None:
    assert cc.resolve_row(_row("asyncio"), ui, CONTRACTS, _index(), {}).gaps == []
