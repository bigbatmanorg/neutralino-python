"""Drift guard tests for the inventory tooling (T01, spec 04 step 6).

The scanner runs against a tiny synthetic upstream tree (never the real
.upstream): a renamed controller field must make ``scan_upstream.py --check``
fail, and ``check_inventory`` must reject inventory args that no longer match
the fields a controller reads.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
SCAN = REPO / "tools" / "inventory" / "scan_upstream.py"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, REPO / "tools" / "inventory" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


check_inventory = _load("check_inventory")

ROUTER = """\
std::map<string, router::NativeMethod> methodMap = {
    {"filesystem.writeFile", fs::controllers::writeFile},
    {"filesystem.copy", fs::controllers::copy},
    // {"custom.add", custom::controllers::add}
};
"""

FS_CPP = """\
namespace fs {
namespace controllers {

json __writeOrAppendFile(const json &input, bool append = false) {
    json output;
    const auto missingRequiredField = helpers::missingRequiredField(input, {"path", "data"});
    string path = input["path"].get<string>();
    string data = input["data"].get<string>();
    return output;
}

json writeFile(const json &input) {
    return __writeOrAppendFile(input);
}

json copy(const json &input) {
    json output;
    // input["commented"] is not a field
    if(!helpers::hasRequiredFields(input, {"source", "destination"})) {
        return output;
    }
    if(helpers::hasField(input, "recursive")) {
        bool r = input["recursive"].get<bool>();
    }
    return output;
}

} // namespace controllers
} // namespace fs
"""

CLIENT_FS = """\
import { sendMessage } from '../ws/websocket';

export function writeFile(path: string, data: string): Promise<void> {
    return sendMessage('filesystem.writeFile', { path, data });
};

export function copy(source: string, destination: string, options?: CopyOptions): Promise<void> {
    return sendMessage('filesystem.copy', { source, destination, ...options });
};
"""


def _tree(root: Path) -> Path:
    files = {
        "core/server/router.cpp": ROUTER,
        "core/api/fs/fs.cpp": FS_CPP,
        "core/errors.cpp": 'case NE_FS_FILWRER: return "NE_FS_FILWRER";\n',
        "core/settings.cpp": "jsSnippet += \"var NL_OS='Linux';\";\n",
        "client/src/index.ts": "export * as filesystem from './api/filesystem';\n",
        "client/src/api/filesystem.ts": CLIENT_FS,
        "client/src/types/events.ts": "export type Builtin = 'ready';\n",
    }
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root


def _scan(root: Path, out: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCAN), "--root", str(root), "--out", str(out), *extra],
        capture_output=True,
        text=True,
        check=False,
    )


def test_scan_records_controller_fields_and_client_payload(tmp_path: Path) -> None:
    root = _tree(tmp_path / "up")
    out = tmp_path / "scan.json"
    assert _scan(root, out).returncode == 0
    scan = json.loads(out.read_text())
    routes = {r["route"]: r for r in scan["routes"]}
    assert routes["filesystem.writeFile"]["fields"] == ["data", "path"]
    assert routes["filesystem.writeFile"]["fields_required"] == ["data", "path"]
    assert routes["filesystem.copy"]["fields"] == ["destination", "recursive", "source"]
    assert routes["filesystem.copy"]["fields_required"] == ["destination", "source"]
    assert routes["custom.add"]["commented_out"] is True
    exports = {x["export"]: x for x in scan["client_exports"]}
    assert exports["filesystem.copy"]["params"] == ["source", "destination", "options"]
    assert exports["filesystem.copy"]["payload"] == {
        "keys": ["source", "destination"],
        "spreads": ["options"],
    }
    assert _scan(root, out, "--check").returncode == 0


def test_scan_check_fails_on_renamed_controller_field(tmp_path: Path) -> None:
    root = _tree(tmp_path / "up")
    out = tmp_path / "scan.json"
    assert _scan(root, out).returncode == 0
    fs = root / "core/api/fs/fs.cpp"
    fs.write_text(fs.read_text().replace('input["recursive"]', 'input["deep"]'))
    fs.write_text(fs.read_text().replace('"recursive"', '"deep"'))
    r = _scan(root, out, "--check")
    assert r.returncode == 1
    assert "drifted" in r.stderr


def test_scan_check_fails_on_renamed_client_payload_key(tmp_path: Path) -> None:
    root = _tree(tmp_path / "up")
    out = tmp_path / "scan.json"
    assert _scan(root, out).returncode == 0
    ts = root / "client/src/api/filesystem.ts"
    ts.write_text(ts.read_text().replace("{ path, data }", "{ path, contents: data }"))
    assert _scan(root, out, "--check").returncode == 1


# ------------------------------------------------------------ check_inventory


def _arg(name: str, typ: str = "str") -> dict[str, Any]:
    return {"name": name, "python_name": name, "type": typ, "required": True, "encode": None}


def _entry(eid: str, args: list[dict[str, Any]], shape: str = "object") -> dict[str, Any]:
    return {
        "id": eid,
        "category": "native",
        "status": "wrapped",
        "native_route": eid,
        "client_export": eid,
        "wire_methods": [eid],
        "data_shape": shape,
        "args": args,
        "returns": "void",
        "decode": None,
        "python": {"namespace": "filesystem", "name": eid.split(".")[1]},
        "notes": "",
    }


def _scan_doc(fields: dict[str, list[str]]) -> dict[str, Any]:
    return {
        "routes": [{"route": r, "fields": f} for r, f in fields.items()],
        "client_exports": [
            {
                "export": r,
                "payload": {"keys": f, "spreads": []},
                "native_methods": [r],
                "delegates": [],
                "uses_fetch": False,
                "uses_dom": False,
            }
            for r, f in fields.items()
        ],
    }


def _inv(*entries: dict[str, Any]) -> dict[str, Any]:
    return {"types": {"Perm": {"all?": "bool", "ownerRead?": "bool"}}, "entries": list(entries)}


def _check(inv: dict[str, Any], scan: dict[str, Any], allow: dict[str, Any]) -> list[str]:
    """check() on a synthetic tree, without the real tree's allowlists."""
    return check_inventory.check(inv, scan, allow, client_allow={}, param_allow={}, codec_allow={})


def test_check_inventory_accepts_matching_args() -> None:
    inv = _inv(_entry("filesystem.writeFile", [_arg("path", "path"), _arg("data")]))
    scan = _scan_doc({"filesystem.writeFile": ["data", "path"]})
    assert _check(inv, scan, allow={}) == []


def test_check_inventory_rejects_renamed_controller_field() -> None:
    inv = _inv(_entry("filesystem.writeFile", [_arg("path", "path"), _arg("data")]))
    scan = _scan_doc({"filesystem.writeFile": ["contents", "path"]})
    scan["client_exports"][0]["payload"]["keys"] = ["path", "data"]
    problems = _check(inv, scan, allow={})
    assert any("filesystem.writeFile" in p and "contents" in p for p in problems), problems


def test_check_inventory_rejects_renamed_client_payload_key() -> None:
    inv = _inv(_entry("filesystem.writeFile", [_arg("path", "path"), _arg("data")]))
    scan = _scan_doc({"filesystem.writeFile": ["data", "path"]})
    scan["client_exports"][0]["payload"]["keys"] = ["path", "contents"]
    problems = _check(inv, scan, allow={})
    assert any("client sends" in p and "contents" in p for p in problems), problems


def test_check_inventory_expands_spread_types() -> None:
    e = _entry(
        "filesystem.setPermissions",
        [_arg("path", "path"), _arg("permissions", "Perm")],
        shape="object:spread=permissions",
    )
    scan = _scan_doc({"filesystem.setPermissions": ["all", "ownerRead", "path"]})
    scan["client_exports"][0]["payload"]["keys"] = ["path"]
    assert _check(_inv(e), scan, allow={}) == []


def test_check_inventory_allowlist_must_match_exact_difference() -> None:
    inv = _inv(_entry("window.beginDrag", [_arg("screenX", "int"), _arg("screenY", "int")]))
    scan = _scan_doc({"window.beginDrag": []})
    scan["client_exports"][0]["payload"]["keys"] = ["screenX", "screenY"]
    allow = {
        "window.beginDrag": {
            "extra": ["screenX", "screenY"],
            "missing": [],
            "reason": "client sends them, controller ignores them",
        }
    }
    assert _check(inv, scan, allow=allow) == []
    assert _check(inv, scan, allow={}) != []
    # A further upstream change to an allowlisted entry is still drift.
    drift = copy.deepcopy(scan)
    drift["routes"][0]["fields"] = ["pointer"]
    assert _check(inv, drift, allow=allow) != []


def test_check_inventory_allowlist_entries_have_reasons() -> None:
    for eid, item in check_inventory.ARG_ALLOWLIST.items():
        assert item["reason"].strip(), eid


@pytest.mark.skipif(
    not (REPO / ".upstream" / "core").is_dir(), reason="pinned sources not in .upstream"
)
def test_committed_contracts_match_pinned_sources() -> None:
    for tool in ("scan_upstream.py", "author_contracts.py"):
        r = subprocess.run(
            [sys.executable, str(REPO / "tools" / "inventory" / tool), "--check"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert r.returncode == 0, (tool, r.stdout, r.stderr)


# ------------------------------------- semantic drift against the real scan


REAL_INV = json.loads((REPO / "contracts" / "api-inventory.json").read_text())
REAL_SCAN = json.loads((REPO / "contracts" / "upstream-scan.json").read_text())


def _e(inv: dict[str, Any], eid: str) -> dict[str, Any]:
    return next(e for e in inv["entries"] if e["id"] == eid)


def _a(inv: dict[str, Any], eid: str, name: str) -> dict[str, Any]:
    return next(a for a in _e(inv, eid)["args"] if a["name"] == name)


def _swap_routes(inv: dict[str, Any]) -> None:
    _e(inv, "window.maximize").update(
        native_route="window.minimize", wire_methods=["window.minimize"]
    )
    _e(inv, "window.minimize").update(
        native_route="window.maximize", wire_methods=["window.maximize"]
    )


# Consistent inventory edits that regenerate cleanly and used to pass every
# check (audit API-2, scratch mutate.py); each must now be reported.
MUTATIONS: dict[str, tuple[Any, str]] = {
    "delete_entry_chown": (lambda inv: inv["entries"].remove(_e(inv, "filesystem.chown")), "chown"),
    "rename_key_stdIn": (
        lambda inv: _a(inv, "os.execCommand", "stdIn").update(name="stdin"),
        "os.execCommand",
    ),
    "default_beginDrag_1": (
        lambda inv: _a(inv, "window.beginDrag", "screenX").update(default=1),
        "window.beginDrag:screenX",
    ),
    "omit_to_required_broadcast_data": (
        lambda inv: _a(inv, "app.broadcast", "data").update(required=True, default=None),
        "app.broadcast:data",
    ),
    "category_native_to_browser_only": (
        lambda inv: _e(inv, "computer.getArch").update(category="browser-only"),
        "computer.getArch",
    ),
    "category_native_to_clienthelper": (
        lambda inv: _e(inv, "computer.getArch").update(category="client-helper"),
        "computer.getArch",
    ),
    "status_wrapped_to_unsupported": (
        lambda inv: _e(inv, "computer.getArch").update(status="unsupported"),
        "computer.getArch",
    ),
    "bytes_to_str_writeBinary": (
        lambda inv: _a(inv, "filesystem.writeBinaryFile", "data").update(type="str"),
        "filesystem.writeBinaryFile",
    ),
    "decode_none_readBinary": (
        lambda inv: _e(inv, "filesystem.readBinaryFile").update(decode=None, returns="str"),
        "filesystem.readBinaryFile",
    ),
    "native_route_swap": (_swap_routes, "window.maximize"),
    "wire_method_helper_changed": (
        lambda inv: _e(inv, "net.get").update(wire_methods=["os.execCommand"]),
        "net.get",
    ),
    "drop_optional_arg_relpath_base": (
        lambda inv: _e(inv, "filesystem.getRelativePath")["args"].remove(
            _a(inv, "filesystem.getRelativePath", "base")
        ),
        "filesystem.getRelativePath",
    ),
    "type_int_to_str_move": (
        lambda inv: _a(inv, "window.move", "x").update(type="str"),
        "window.move:x",
    ),
    "spread_to_object_setPerm": (
        lambda inv: _e(inv, "filesystem.setPermissions").update(data_shape="object"),
        "filesystem.setPermissions",
    ),
    "readImage_default_changed": (
        lambda inv: _a(inv, "clipboard.readImage", "format").update(default="rgba"),
        "clipboard.readImage:format",
    ),
    "setSize_single_call": (
        lambda inv: _e(inv, "window.setSize").update(wire_methods=["window.setSize"]),
        "window.setSize",
    ),
    "native_without_export_category": (
        lambda inv: _e(inv, "window.setBadge").update(category="client-helper"),
        "window.setBadge",
    ),
}


def test_committed_inventory_passes_semantic_checks() -> None:
    assert check_inventory.check(REAL_INV, REAL_SCAN) == []


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_check_inventory_reports_mutation(name: str) -> None:
    mutate, needle = MUTATIONS[name]
    inv = copy.deepcopy(REAL_INV)
    mutate(inv)
    problems = check_inventory.check(inv, REAL_SCAN)
    assert any(needle in p for p in problems), (name, problems)


def test_semantic_allowlists_have_reasons_and_go_stale() -> None:
    for table in (check_inventory.CLIENT_ALLOWLIST, check_inventory.PARAM_ALLOWLIST):
        for key, item in table.items():
            assert item["reason"].strip(), key
    for key, reason in check_inventory.CODEC_ALLOWLIST.items():
        assert reason.strip(), key
    # An allowlisted helper that the client stops needing is reported.
    scan = copy.deepcopy(REAL_SCAN)
    x = next(x for x in scan["client_exports"] if x["export"] == "window.setSize")
    x["native_methods"] = ["window.getSize", "window.setSize"]
    problems = check_inventory.check(REAL_INV, scan)
    assert any("window.setSize" in p and "no longer matches" in p for p in problems), problems


AUTHOR = REPO / "tools" / "inventory" / "author_inventory.py"


def test_author_inventory_check_detects_drift(tmp_path: Path) -> None:
    # The reviewed source and the committed JSON must agree (it reads only the
    # committed scan, so no .upstream is needed).
    r = subprocess.run(
        [sys.executable, str(AUTHOR), "--check"], capture_output=True, text=True, check=False
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    edited = tmp_path / "api-inventory.json"
    inv = copy.deepcopy(REAL_INV)
    _e(inv, "window.move")["notes"] = "hand edit"
    edited.write_text(json.dumps(inv, indent=2, ensure_ascii=False) + "\n")
    before = edited.read_text()
    r = subprocess.run(
        [sys.executable, str(AUTHOR), "--check", "--out", str(edited)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert "drifted" in r.stderr
    assert edited.read_text() == before  # --check never writes
