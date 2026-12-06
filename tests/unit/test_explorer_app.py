"""The packaged Explorer app without a runtime: every route builds, the window's
component count stays bounded while all routes are visited, the generated
preview code builds the same tree as the preview, every block sample builds,
and search ranks and filters."""

from __future__ import annotations

import importlib.util
import json
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.development import catalogue

REPO = Path(__file__).resolve().parents[2]
EXPLORER = REPO / "src" / "neutralino" / "_data" / "explorer"
_spec = importlib.util.spec_from_file_location("neutralino_explorer_app_unit", EXPLORER / "app.py")
assert _spec and _spec.loader
mod: Any = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = mod
_spec.loader.exec_module(mod)
CAT = json.loads((EXPLORER / "catalogue.json").read_text("utf-8"))


def _shape(node: dict[str, Any]) -> Any:
    return (
        node["type"],
        sorted(node.get("props", {}).items(), key=lambda kv: kv[0]),
        {k: [_shape(c) for c in v] for k, v in sorted(node.get("slots", {}).items())},
    )


def test_all_routes_build_and_retention_is_bounded() -> None:
    app = ui.AsyncApplication(title="explorer unit", profile="restricted")
    ex = mod.build(app)
    w = app.main_window
    routes = ["/", *(f"/group/{g['id']}" for g in CAT["groups"])]
    routes += [mod.entry_route(e["id"]) for e in CAT["entries"]]
    assert len(routes) == 1 + 8 + 449 + 12  # home, groups, frozen rows, additions
    for route in [*routes, *routes[:10]]:  # revisits refill emptied pages
        ex.show(w, route)
        assert w.route == route and ex.pages[route]["title"] is not None
        page = w.session.current_page()
        assert page.to_node()["slots"]["children"], route
        assert len(w.session.nodes) < 5000, route
    assert len(ex.pages) <= ex.MAX_FILLED


@pytest.mark.parametrize("name", sorted(CAT["components"]))
def test_preview_code_builds_the_preview_tree(name: str) -> None:
    for example in CAT["components"][name]["examples"]:
        spec = {"type": name, **example}
        code = catalogue.python_from_example(spec)
        built = catalogue.component_from_example(spec)
        ns: dict[str, Any] = {"ui": ui}
        with ui.detached(), ui.Stack() as holder:
            exec(compile(code, f"<{name}>", "exec"), ns)  # code generated from our own contract
        assert len(holder.children) == 1, code
        assert _shape(holder.children[0].to_node()) == _shape(built.to_node()), code


def test_terminal_previews_write_output_and_start_no_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import neutralino.ui.components._terminal as term_mod

    previews = mod._load_previews()
    attached: list[Any] = []
    monkeypatch.setattr(
        term_mod.TerminalRuntime, "attach_session", lambda self, *a, **k: attached.append(a)
    )
    for name in ("TerminalPanel", "ProcessOutput"):
        with ui.detached(), ui.Stack() as holder:
            block = previews.block_preview(name, None)
        assert holder.children and block.terminal.export(), name
        assert block.terminal.session is None
    assert attached == []


def test_every_block_row_has_a_sample() -> None:
    previews = mod._load_previews()
    rows = [e for e in CAT["entries"] if e["block"]]
    assert len(rows) >= 82
    for e in rows:
        b = e["block"]
        with ui.detached(), ui.Stack() as holder:
            previews.block_preview(b["name"], b["variant"])
        assert holder.children, e["id"]


def test_search_ranks_and_filters() -> None:
    cat = mod.Catalogue(EXPLORER)
    assert cat.search("")[:1] == []
    assert cat.search("ActionIcon")[0]["id"] == "core.buttons.action-icon"
    assert cat.search("broadcast events")[0]["id"] == "native.app.broadcast"
    assert all("button" in json.dumps(e).lower() for e in cat.search("button"))
    with pytest.raises(FileNotFoundError):
        cat.source_path("../catalogue.json")
    with pytest.raises(FileNotFoundError):
        cat.source_path("sources/../app.py")


def test_an_entry_whose_example_is_missing_says_so_instead_of_showing_code() -> None:
    app = ui.AsyncApplication(title="explorer unit missing", profile="restricted")
    ex = mod.build(app)
    e = ex.catalogue.entries["workspace.calendar"]
    e["example"] = {**e["example"], "missing": True}
    route = mod.entry_route(e["id"])
    ex.show(app.main_window, route)
    parts = ex.pages[route]
    assert "not part of this build" in parts["missing"].to_node()["props"]["text"]
    assert "source" not in parts and "run" not in parts


# ---------------------------------------------------------------- property editor
def _entry_page(eid: str) -> tuple[Any, dict[str, Any]]:
    app = ui.AsyncApplication(title=f"explorer unit {eid}", profile="restricted")
    ex = mod.build(app)
    route = mod.entry_route(eid)
    ex.show(app.main_window, route)
    return ex, ex.pages[route]


def test_coerce_maps_control_values_to_contract_kinds() -> None:
    from neutralino.types import UNSET

    assert catalogue.coerce({"kind": "boolean"}, True) is True
    with pytest.raises(ValueError, match="true or false"):
        catalogue.coerce({"kind": "boolean"}, "yes")
    enum = {"kind": "enum", "values": ["left", "right"]}
    assert catalogue.coerce(enum, "left") == "left"
    with pytest.raises(ValueError, match="'middle' is not one of: left, right"):
        catalogue.coerce(enum, "middle")
    assert (
        catalogue.coerce({"kind": "integer"}, 3.0) == 3
        and catalogue.coerce({"kind": "integer"}, "") is UNSET
    )
    with pytest.raises(ValueError, match="whole number"):
        catalogue.coerce({"kind": "integer"}, 2.5)
    assert catalogue.coerce({"kind": "number"}, "2.5") == 2.5
    assert (
        catalogue.coerce({"kind": "size"}, "lg") == "lg"
        and catalogue.coerce({"kind": "string"}, None) == ""
    )
    assert catalogue.coerce({"kind": "json"}, '{"a": [1]}') == {"a": [1]}
    assert catalogue.coerce({"kind": "records"}, "  ") is UNSET
    with pytest.raises(ValueError, match=r"invalid JSON: .*line 1, column"):
        catalogue.coerce({"kind": "json"}, "{nope")


def test_editor_sets_props_on_the_real_preview_and_reset_restores_them() -> None:
    ex, parts = _entry_page("core.inputs.switch")
    route = mod.entry_route("core.inputs.switch")
    ed = parts["edit"]
    comp = ed["component"]
    assert comp is parts["preview_roots"][0] and type(comp).__name__ == "Switch"
    kinds = {n: type(c).__name__ for n, c in ed["controls"].items()}
    assert kinds["checked"] == "Switch" and kinds["label_position"] == "Select"
    assert kinds["label"] == "TextInput" and kinds["size"] == "Select"
    # a boolean and an enum: set on the real component, sources follow
    assert ex.edit(route, "checked", False) is None and comp.get_prop("checked") is False
    assert ex.edit(route, "label_position", "left") is None
    assert comp.to_node()["props"]["labelPosition"] == "left"
    files = {f["file_name"]: f["code"] for f in parts["source"].get_prop("code")}
    assert "label_position='left'" in files["preview.py"] and "checked=False" in files["preview.py"]
    assert (
        'labelPosition="left"' in files["Example.jsx"] and "checked={false}" in files["Example.jsx"]
    )
    # an invalid value: error next to the control, the preview unchanged
    err = ex.edit(route, "label_position", "middle")
    assert err and "middle" in err
    assert ed["controls"]["label_position"].get_prop("error") == err
    assert comp.get_prop("label_position") == "left"
    assert ex.edit(route, "label_position", "right") is None
    assert ed["controls"]["label_position"].to_node()["props"].get("error") is None
    ex.reset(route)
    assert comp.get_prop("checked") is True and "labelPosition" not in comp.to_node()["props"]
    assert ed["controls"]["checked"].get_prop("checked") is True
    assert ed["props"] == ed["spec"]["props"]


def test_invalid_json_prop_shows_the_error_and_keeps_the_preview() -> None:
    ex, parts = _entry_page("core.combobox.select")
    route = mod.entry_route("core.combobox.select")
    ed = parts["edit"]
    before = ed["component"].to_node()["props"]["data"]
    assert type(ed["controls"]["data"]).__name__ == "JsonInput"
    err = ex.edit(route, "data", "[1, 2")
    assert err and err.startswith("invalid JSON")
    assert ed["controls"]["data"].get_prop("error") == err
    assert ed["component"].to_node()["props"]["data"] == before
    assert ex.edit(route, "data", '["A", "B"]') is None
    assert [o["value"] for o in ed["component"].to_node()["props"]["data"]] == ["A", "B"]


# ------------------------------------------------------------ frontend source
def test_jsx_uses_the_renderer_component_wire_props_icons_and_slots() -> None:
    renderers = CAT["renderers"]
    with ui.detached():
        btn = ui.Button("Save", variant="light", left_section=ui.Icon("search", size=14))
        sw = ui.Switch(checked=True, label='Say "hi"', label_position="left")
        html = ui.Html("<b>x</b>")
    jsx = mod.jsx_from_nodes([btn.to_node(), sw.to_node(), html.to_node()], renderers)
    assert "import { Button, Switch } from '@mantine/core';" in jsx
    assert "import { IconSearch } from '@tabler/icons-react';" in jsx
    assert '<Button variant="light" leftSection={<IconSearch size={14} />}>' in jsx
    assert "Save" in jsx
    assert '<Switch checked label={"Say \\"hi\\""} labelPosition="left" />' in jsx
    assert "ui.Html: drawn by the neutralino renderer's own adapter" in jsx
    assert "export function Example()" in jsx


def test_native_rows_get_neutralino_client_calls_from_the_inventory() -> None:
    e = next(x for x in CAT["entries"] if x["id"] == "native.filesystem.read-write")
    js = mod.js_from_native(e["native"])
    assert "await Neutralino.filesystem.readFile(path, { pos, size });" in js
    assert "filesystem.writeFile" in js.split("must include:")[1].splitlines()[1]
    w = next(x for x in CAT["entries"] if x["id"] == "native.filesystem.watcher")
    assert "Neutralino.events.on('watchFile'" in mod.js_from_native(w["native"])
    badge = next(x for x in CAT["entries"] if x["id"] == "native.window.icon-badge")
    assert "window.setBadge has no neutralino.js export" in mod.js_from_native(badge["native"])


def test_source_tabs_per_classification() -> None:
    _, parts = _entry_page("native.app.broadcast")
    names = [f["file_name"] for f in parts["source"].get_prop("code")]
    assert names == ["broadcast.py", "frontend.js"] and "frontend_note" not in parts
    _, parts = _entry_page("ui.application.navbars.navbar-search")
    assert [f["file_name"] for f in parts["source"].get_prop("code")] == ["Example.jsx"]
    _, parts = _entry_page("core.theming.polymorphic")  # frontend-behaviour
    assert "source" not in parts
    assert "runs inside the" in parts["frontend_note"].get_prop("text")


# ------------------------------------------------------------------- RPC log
def test_redaction_is_nested_case_insensitive_and_bounded() -> None:
    value = {
        "Authorization": "Bearer abc",
        "nested": [{"api_key": "k", "API-KEY": "k2", "x": 1}, {"deep": {"Password": "p"}}],
        "SessionToken": "t",
        "cookie": "c",
        "client_secret": "s",
        "long": "y" * 500,
        "many": list(range(50)),
    }
    out = mod.redact(value)
    text = json.dumps(out)
    for secret in ("Bearer abc", '"k"', '"k2"', '"p"', '"t"', '"c"', '"s"'):
        assert secret not in text
    assert out["nested"][0]["x"] == 1 and text.count("[redacted]") == 7
    assert len(out["long"]) == mod.PREVIEW_CHARS + 1 and len(out["many"]) == 21
    p = mod.preview(value)
    assert len(p) <= mod.PREVIEW_CHARS and p.endswith("…") and "Bearer" not in p


def test_call_log_is_a_ring_buffer_and_patches_do_not_refresh() -> None:
    log = mod.CallLog(size=3)
    changes: list[int] = []
    log.on_change = lambda: changes.append(1)
    for i in range(5):
        log.record(
            {
                "direction": "in",
                "kind": "request",
                "method": f"m{i}",
                "params": {"token": "x"},
                "duration": 0.0123,
                "error": "TIMEOUT" if i == 3 else None,
            }
        )
    log.record(
        {
            "direction": "out",
            "kind": "request",
            "method": "ui_internal.patch",
            "params": {"ops": []},
            "duration": 0.001,
            "error": None,
        }
    )
    rows = log.rows()
    assert [r[0].split(": ")[1].split(" ")[0] for r in rows] == ["ui_internal.patch", "m4", "m3"]
    assert rows[1][0].endswith("page → Python: m4 · ok · 12.3 ms")  # newest first, max 3
    assert rows[2][0].endswith("m3 · TIMEOUT · 12.3 ms")
    assert rows[1][1] == '{"token": "[redacted]"}'
    assert len(changes) == 5  # the patch did not ask for a refresh
    log.clear()
    assert log.rows() == []


def test_explorer_log_drawer_shows_recorded_calls() -> None:
    ex, parts = _entry_page("core.buttons.button")
    ex._open_log(parts)
    assert parts["rpc_drawer"].opened is True
    ex.calls.record(
        {
            "direction": "in",
            "kind": "request",
            "method": "ui_internal.events",
            "params": {"password": "hunter2"},
            "duration": 0.002,
            "error": None,
        }
    )
    body = parts["rpc_table"].get_prop("data")["body"]
    assert "ui_internal.events · ok" in body[0][0] and "hunter2" not in json.dumps(body)
    ex._clear_log()
    assert parts["rpc_table"].get_prop("data")["body"] == []


# ------------------------------------------------------------ standalone export
def test_export_writes_a_runnable_app_and_never_overwrites(tmp_path: Path) -> None:
    ex, parts = _entry_page("core.inputs.switch")
    route = mod.entry_route("core.inputs.switch")
    ex.edit(route, "label", "Exported label")
    parts["export_dir"].value = str(tmp_path / "out" / "switch")
    path = ex.export(route)
    root = tmp_path / "out" / "switch"
    assert path == root / "app.py" and path.is_file()  # the shim "Run exported" starts
    # F02-05: the same planner as neutralino init; the example is the app module
    from neutralino.development import generator
    from neutralino.development.appspec import ApplicationSpec

    spec = ApplicationSpec.create("Switch")
    planned = {e.path for e in generator.plan_package(spec)}
    assert planned <= {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    module = root / spec.package / "app.py"
    code = module.read_text("utf-8")
    assert "from neutralino import ui" in code and "label='Exported label'" in code
    imports = [ln for ln in code.splitlines() if ln.startswith(("import ", "from "))]
    assert imports == ["from neutralino import ui"]  # public API only
    assert "def main() -> None:" in code
    compile(code, str(module), "exec")
    tests = subprocess.run(  # the project's own generated tests hold for the export
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert tests.returncode == 0 and " passed" in tests.stdout, tests.stdout + tests.stderr
    ns = runpy.run_path(str(module), run_name="exported")  # builds the app, does not run it
    app = ns["app"]
    app.main_window.navigate("/")
    labels = [
        c.get_prop("label")
        for c in app.main_window.session.current_page().walk()
        if type(c).__name__ == "Switch"
    ]
    assert labels[0] == "Exported label"  # the edited first example; the others as written
    # a second export refuses to overwrite; a file path or a relative path is refused
    assert ex.export(route) is None
    assert "already exists" in parts["export_status"].get_prop("text")
    assert module.read_text("utf-8") == code
    with pytest.raises(ValueError, match="not a directory"):
        mod.export_example(path, code)
    with pytest.raises(ValueError, match="absolute"):
        mod.export_example("relative/dir", code)
    if sys.platform == "win32":
        return  # directory mode bits do not block writes on Windows (no POSIX permissions)
    blocked = tmp_path / "ro"
    blocked.mkdir(mode=0o500)
    try:
        with pytest.raises(ValueError, match="cannot write"):
            mod.export_example(blocked / "sub", code)
    finally:
        blocked.chmod(0o700)


def test_run_exported_script_keeps_the_users_directory(tmp_path: Path) -> None:
    script = tmp_path / "app.py"
    script.write_text("print('ok')\n")
    runner = mod.Runner(mod.Catalogue(EXPLORER))
    proc = runner.start_script("x#export", script)
    assert proc.args == [sys.executable, str(script)] and proc.wait(30) == 0
    assert runner.stop("x#export") == 0 and script.is_file()


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_export_never_follows_a_link_at_app_py(tmp_path: Path) -> None:
    """The export goes through the project writer (A-F01-01): a dangling
    app.py link is refused instead of creating its target."""
    out = tmp_path / "out"
    out.mkdir()
    victim = tmp_path / "victim.py"
    (out / "app.py").symlink_to(victim)
    with pytest.raises(ValueError, match="symlink"):
        mod.export_example(out, "print('x')\n")
    assert not victim.exists()


def test_export_equals_init_plus_the_app_module(tmp_path: Path) -> None:
    """F06-05 parity: an Explorer export is exactly ``neutralino init`` for the
    same name, with the package's app module replaced by the exported code."""
    from neutralino import cli

    code = '"""Exported."""\n\n\ndef main() -> None:\n    print("x")\n'
    exported = tmp_path / "exported"
    mod.export_example(exported, code, "Parity Demo")
    inited = tmp_path / "inited"
    assert cli.main(["init", str(inited), "--name", "Parity Demo"]) == 0

    def tree(root: Path) -> dict[str, bytes]:
        return {
            p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*"))
            if p.is_file()
        }

    got, want = tree(exported), tree(inited)
    assert want["parity_demo/app.py"] != code.encode("utf-8")
    want["parity_demo/app.py"] = code.encode("utf-8")
    assert got == want


def test_catalogue_service_serves_the_explorer_catalogue() -> None:
    svc = catalogue.CatalogueService()  # the packaged copy (data_dir)
    assert isinstance(mod.Catalogue(EXPLORER), catalogue.CatalogueService)
    assert len(svc.entries) == len(CAT["entries"]) and svc.groups == CAT["groups"]
    assert svc.entry("native.app.broadcast")["id"] == "native.app.broadcast"
    with pytest.raises(catalogue.ValidationError, match="no entry"):
        svc.entry("no.such.row")
    examples = svc.examples()
    assert examples and all(svc.entries[x["id"]]["example"]["runnable"] for x in examples)
    native = svc.examples("native")
    assert native and {x["group"] for x in native} == {"native"}
    first = examples[0]
    assert svc.source(first["source"]) == svc.source_path(first["source"]).read_text("utf-8")
    assert first["source"] in first["files"]
    with pytest.raises(FileNotFoundError):
        svc.source("../catalogue.json")
