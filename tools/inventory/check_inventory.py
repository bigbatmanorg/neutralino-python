"""Validate contracts/api-inventory.json against contracts/upstream-scan.json.

Fails on: a native route or client export without an entry, an entry naming a
route/export the scan does not know, duplicates, unknown categories/statuses,
unknown type names, wrapped entries without a Python name, and argument
drift: the wire field names of every entry with a native route must equal the
request fields the pinned C++ controller reads (``fields`` in the scan), and
every key the official client puts in its payload literal must be an inventory
arg. ``object:spread=<arg>`` entries are compared with the fields of that
arg's type. Intentional differences are listed in ARG_ALLOWLIST with a reason
and must match the actual difference exactly, so further drift still fails.

Client semantics are derived from the scan of the official client:

- ``wire_methods`` must equal the native methods the export sends (scan
  ``native_methods``; ``[native_route]`` for a route without an export), and
  ``category`` must be the one the export's calls imply (``native``: exactly
  its own route, no fetch; ``client-helper``: other native calls, delegates to
  os/filesystem or fetch; ``browser-only``: neither). Multi-call helpers the
  scan cannot follow (local helper calls) are in CLIENT_ALLOWLIST with their
  exact wire methods, category and a reason.
- Every client parameter that is also an inventory arg must agree on
  optionality, on the default (a JS literal default must be the inventory
  default; an optional parameter without one is omitted, ``<omit>``) and on
  the primitive type. Exceptions: PARAM_ALLOWLIST, exact differences.
- base64: ``returns: bytes`` iff ``decode: base64``, a ``bytes`` arg iff
  ``encode: base64``, and an export that decodes/encodes with the client's
  base64 helpers must have the matching decode/encode (CODEC_ALLOWLIST).

Run: uv run python tools/inventory/check_inventory.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]

CATEGORIES = {"native", "client-helper", "browser-only"}
STATUSES = {"wrapped", "sdk-equivalent", "js-only", "unsupported"}
PRIMITIVES = {"str", "int", "float", "bool", "bytes", "path", "JSON", "JSONObject", "void", "None"}


# entry id -> exact documented difference between inventory args ("extra": not
# read by the controller, "missing": read by the controller but not an arg).
ARG_ALLOWLIST: dict[str, dict[str, Any]] = {
    "clipboard.readImage": {
        "extra": ["format"],
        "missing": [],
        "reason": "format is applied client-side to the returned pixels (as in the official "
        "client) and never sent on the wire",
    },
    "window.beginDrag": {
        "extra": ["screenX", "screenY"],
        "missing": [],
        "reason": "the official client sends screenX/screenY; the pinned controller ignores "
        "them and drags from the pointer position. Sent for wire parity",
    },
    "window.setMainMenu": {
        "extra": ["menu"],
        "missing": [],
        "reason": "the payload is the menu array itself (data_shape array:menu), not an object "
        "with fields; the controller passes the whole input to window::setMainMenu",
    },
}


# entry id -> wire methods and category the scan cannot derive, because the
# official client reaches them through local helper calls.
CLIENT_ALLOWLIST: dict[str, dict[str, Any]] = {
    "app.restartProcess": {
        "wire_methods": ["os.execCommand", "app.exit"],
        "category": "client-helper",
        "reason": "the client runs os.execCommand(command, {background: true}) and then "
        "calls its local exit() (app.exit); the scan sees only the os delegate",
    },
    "extensions.dispatch": {
        "wire_methods": ["extensions.getStats", "extensions.dispatch"],
        "category": "client-helper",
        "reason": "the client calls its local getStats() (extensions.getStats) to check "
        "loaded/connected before sending extensions.dispatch",
    },
    "updater.install": {
        "wire_methods": [
            "filesystem.writeBinaryFile",
            "filesystem.appendBinaryFile",
            "filesystem.move",
        ],
        "category": "client-helper",
        "reason": "ADR-009: the SDK writes the fetched bundle in chunks to <bundle>.download "
        "and moves it over the bundle; the client writes it with one writeBinaryFile",
    },
    "window.create": {
        "wire_methods": ["os.execCommand"],
        "category": "client-helper",
        "reason": "the client builds a command line and calls os.execCommand (a delegate, "
        "not a sendMessage)",
    },
    "window.setSize": {
        "wire_methods": ["window.getSize", "window.setSize"],
        "category": "client-helper",
        "reason": "the client calls its local getSize() (window.getSize) and merges it "
        "into the window.setSize payload",
    },
    **{
        f"net.{verb}": {
            "wire_methods": ["net.request"],
            "category": "client-helper",
            "reason": f"the client calls its local request(url, '{verb.upper()}', "
            "options), which sends net.request",
        }
        for verb in ("get", "post", "put", "patch", "delete", "head", "options")
    },
}

# "<entry id>:<client parameter>" -> exact differences between the client
# parameter and the inventory arg of the same name.
PARAM_ALLOWLIST: dict[str, dict[str, Any]] = {
    "computer.sendKey:state": {
        "differences": ["client requires it; inventory makes it optional"],
        "reason": "the client sends {key, state} and drops an undefined state, so omitting it "
        "is the client's wire for a call without state (native default: press)",
    },
    "filesystem.setPermissions:mode": {
        "differences": ["client requires it; inventory makes it optional"],
        "reason": "an undefined mode is dropped from the client's payload; the native "
        "controller then applies its default (ADD)",
    },
    "net.request:method": {
        "differences": ["client omits it when not given; inventory default is 'GET'"],
        "reason": "the client sends method || 'GET' upper-cased, so the wire always "
        "carries a method and GET is the client's own default",
    },
}

# entry id -> reason the export's base64 helper use is not an arg encode/decode.
CODEC_ALLOWLIST: dict[str, str] = {
    "clipboard.writeImage": "the image's data field is base64-encoded inside the "
    "hand-written wrapper (ClipboardImageInput), not a top-level bytes arg",
}

# TS parameter type -> inventory arg types it may map to.
TS_TYPES: dict[str, set[str]] = {
    "number": {"int", "float"},
    "string": {"str", "path"},
    "boolean": {"bool"},
    "ArrayBuffer": {"bytes"},
    "string | null": {"str | None"},
}


def _derived_client(e: dict[str, Any], x: dict[str, Any] | None) -> tuple[list[str], str]:
    """(wire methods, category) implied by the scan of the official client."""
    route = e["native_route"]
    if x is None:
        return ([route], "native") if route else ([], "client-helper")
    wire = sorted(set(x["native_methods"]))
    if route and wire == [route] and not x["uses_fetch"]:
        return wire, "native"
    native_delegates = [d for d in x["delegates"] if d.split(".")[0] in {"os", "filesystem"}]
    if wire or native_delegates or x["uses_fetch"]:
        return wire, "client-helper"
    return wire, "browser-only"


def check_client(
    inv: dict[str, Any], scan: dict[str, Any], allow: dict[str, dict[str, Any]]
) -> list[str]:
    """wire_methods and category against the scan (see module docstring)."""
    problems: list[str] = []
    exports = {x["export"]: x for x in scan["client_exports"]}
    used: set[str] = set()
    for e in inv["entries"]:
        eid = e["id"]
        x = exports.get(e["client_export"]) if e["client_export"] else None
        if e["client_export"] and x is None:
            continue  # reported as an unknown export by check()
        wire, category = _derived_client(e, x)
        actual = sorted(set(e["wire_methods"]))
        a = allow.get(eid)
        if a is not None and (wire != sorted(set(a["wire_methods"])) or category != a["category"]):
            used.add(eid)
            if e["wire_methods"] != a["wire_methods"] or e["category"] != a["category"]:
                problems.append(
                    f"{eid}: wire_methods {e['wire_methods']} / category {e['category']} differ "
                    f"from CLIENT_ALLOWLIST ({a['wire_methods']} / {a['category']})"
                )
            continue
        if actual != wire:
            problems.append(
                f"{eid}: wire_methods {e['wire_methods']} but the official client sends {wire}"
            )
        if e["category"] != category:
            problems.append(f"{eid}: category {e['category']} but the scan implies {category}")
        if e["category"] == "native" and e["wire_methods"] != [e["native_route"]]:
            problems.append(f"{eid}: native entry must send exactly its route {e['native_route']}")
    for eid in sorted(set(allow) - used):
        problems.append(f"{eid}: CLIENT_ALLOWLIST entry no longer matches any difference")
    return problems


def _param_differences(spec: dict[str, Any], arg: dict[str, Any]) -> list[str]:
    diffs: list[str] = []
    if spec.get("rest"):
        return diffs  # ...rest: zero or more values, mapped to a list
    if spec["optional"] and arg["required"]:
        diffs.append("client makes it optional; inventory requires it")
    if not spec["optional"] and not arg["required"]:
        diffs.append("client requires it; inventory makes it optional")
    if "default" in spec:
        js, py = spec["default"], arg.get("default")
        if type(js) is not type(py) or js != py:
            diffs.append(f"client default {js!r}; inventory default {py!r}")
    elif spec["optional"] and not arg["required"] and arg.get("default") != "<omit>":
        diffs.append(f"client omits it when not given; inventory default is {arg.get('default')!r}")
    allowed = TS_TYPES.get(spec.get("type") or "")
    if allowed is not None and arg["type"] not in allowed:
        diffs.append(f"client type {spec['type']}; inventory type {arg['type']}")
    return diffs


def check_params(
    inv: dict[str, Any], scan: dict[str, Any], allow: dict[str, dict[str, Any]]
) -> list[str]:
    """Optionality, defaults and primitive types against the client signature."""
    problems: list[str] = []
    exports = {x["export"]: x for x in scan["client_exports"]}
    used: set[str] = set()
    for e in inv["entries"]:
        x = exports.get(e["client_export"]) if e["client_export"] else None
        if x is None:
            continue
        args = {a["name"]: a for a in e["args"]}
        for spec in x.get("param_specs", []):
            arg = args.get(spec["name"])
            if arg is None:
                continue
            key = f"{e['id']}:{spec['name']}"
            diffs = _param_differences(spec, arg)
            if not diffs:
                continue
            a = allow.get(key)
            if a is not None and sorted(a["differences"]) == sorted(diffs):
                used.add(key)
                continue
            problems.extend(f"{key}: {d}" for d in diffs)
    for key in sorted(set(allow) - used):
        problems.append(f"{key}: PARAM_ALLOWLIST entry no longer matches any difference")
    return problems


def check_codecs(inv: dict[str, Any], scan: dict[str, Any], allow: dict[str, str]) -> list[str]:
    """base64 encode/decode against the types and the client's helper use."""
    problems: list[str] = []
    exports = {x["export"]: x for x in scan["client_exports"]}
    used: set[str] = set()
    for e in inv["entries"]:
        eid = e["id"]
        if (e["returns"] == "bytes") != (e["decode"] == "base64"):
            problems.append(f"{eid}: returns {e['returns']} with decode {e['decode']}")
        encodes = False
        for arg in e["args"]:
            if (arg["type"] == "bytes") != (arg.get("encode") == "base64"):
                problems.append(
                    f"{eid}: arg {arg['name']} {arg['type']} with encode {arg['encode']}"
                )
            encodes |= arg.get("encode") == "base64"
        x = exports.get(e["client_export"]) if e["client_export"] else None
        if x is None:
            continue
        mismatch = []
        if x.get("base64_decode", False) != (e["decode"] == "base64"):
            mismatch.append(
                f"client decodes base64: {x.get('base64_decode')}; decode {e['decode']}"
            )
        if x.get("base64_encode", False) != encodes:
            mismatch.append(f"client encodes base64: {x.get('base64_encode')}; no base64 arg")
        if mismatch and eid in allow:
            used.add(eid)
        elif mismatch:
            problems.extend(f"{eid}: {m}" for m in mismatch)
    for eid in sorted(set(allow) - used):
        problems.append(f"{eid}: CODEC_ALLOWLIST entry no longer matches any difference")
    return problems


def _wire_fields(e: dict[str, Any], types: dict[str, Any]) -> set[str]:
    names = {a["name"] for a in e["args"]}
    shape = e.get("data_shape", "object")
    if shape.startswith("object:spread="):
        spread = shape.split("=", 1)[1]
        arg = next((a for a in e["args"] if a["name"] == spread), None)
        if arg is not None and arg["type"] in types:
            names.discard(spread)
            names |= {f.rstrip("?") for f in types[arg["type"]]}
    return names


def check_args(
    inv: dict[str, Any], scan: dict[str, Any], allow: dict[str, dict[str, Any]]
) -> list[str]:
    problems: list[str] = []
    routes = {r["route"]: r for r in scan["routes"] if not r.get("commented_out")}
    exports = {x["export"]: x for x in scan["client_exports"]}
    used: set[str] = set()
    for e in inv["entries"]:
        eid, r = e["id"], e["native_route"]
        if r is None or r not in routes or routes[r].get("fields") is None:
            continue
        args = _wire_fields(e, inv["types"])
        fields = set(routes[r]["fields"])
        extra, missing = sorted(args - fields), sorted(fields - args)
        if extra or missing:
            a = allow.get(eid)
            if a and sorted(a["extra"]) == extra and sorted(a["missing"]) == missing:
                used.add(eid)
            else:
                problems.append(
                    f"{eid}: args do not match fields read by {routes[r].get('controller', r)}"
                    f" (args not read: {extra}; fields not in args: {missing})"
                )
        x = e["client_export"]
        payload = exports[x].get("payload") if x in exports else None
        if payload:
            unknown = sorted(set(payload["keys"]) - args)
            if unknown:
                problems.append(f"{eid}: client sends {unknown} which are not inventory args")
    for eid in sorted(set(allow) - used):
        problems.append(f"{eid}: ARG_ALLOWLIST entry no longer matches any difference")
    return problems


def _type_names(t: str) -> set[str]:
    names = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", t))
    return names - {"list", "dict"}


def check(
    inv: dict[str, Any],
    scan: dict[str, Any],
    allow: dict[str, dict[str, Any]] | None = None,
    *,
    client_allow: dict[str, dict[str, Any]] | None = None,
    param_allow: dict[str, dict[str, Any]] | None = None,
    codec_allow: dict[str, str] | None = None,
) -> list[str]:
    problems = check_args(inv, scan, ARG_ALLOWLIST if allow is None else allow)
    problems += check_client(inv, scan, CLIENT_ALLOWLIST if client_allow is None else client_allow)
    problems += check_params(inv, scan, PARAM_ALLOWLIST if param_allow is None else param_allow)
    problems += check_codecs(inv, scan, CODEC_ALLOWLIST if codec_allow is None else codec_allow)
    routes = {r["route"] for r in scan["routes"] if not r.get("commented_out")}
    exports = {e["export"] for e in scan["client_exports"]}
    types = set(inv["types"])
    seen_ids: set[str] = set()
    seen_routes: dict[str, str] = {}
    seen_exports: dict[str, str] = {}
    seen_py: dict[tuple[str, str], str] = {}
    for e in inv["entries"]:
        eid = e["id"]
        if eid in seen_ids:
            problems.append(f"duplicate id {eid}")
        seen_ids.add(eid)
        if e["category"] not in CATEGORIES:
            problems.append(f"{eid}: unknown category {e['category']}")
        if e["status"] not in STATUSES:
            problems.append(f"{eid}: unknown status {e['status']}")
        r = e["native_route"]
        if r is not None:
            if r not in routes:
                problems.append(f"{eid}: route {r} not registered upstream")
            if r in seen_routes and e["category"] == "native":
                problems.append(f"{eid}: route {r} already classified by {seen_routes[r]}")
            if e["category"] == "native" or r not in seen_routes:
                seen_routes[r] = eid
        x = e["client_export"]
        if x is not None:
            if x not in exports:
                problems.append(f"{eid}: export {x} not in client")
            if x in seen_exports:
                problems.append(f"{eid}: export {x} already classified by {seen_exports[x]}")
            seen_exports[x] = eid
        for w in e["wire_methods"]:
            if w not in routes:
                problems.append(f"{eid}: wire method {w} is not a native route")
        for arg in e["args"]:
            for n in _type_names(arg["type"]):
                if n not in PRIMITIVES and n not in types:
                    problems.append(f"{eid}: arg {arg['name']} unknown type {n}")
        for n in _type_names(e["returns"]):
            if n not in PRIMITIVES and n not in types:
                problems.append(f"{eid}: unknown return type {n}")
        py = e["python"]
        if e["status"] == "wrapped":
            if not py["name"]:
                problems.append(f"{eid}: wrapped without python name")
            key = (py["namespace"], py["name"])
            if key in seen_py:
                problems.append(f"{eid}: python name {key} clashes with {seen_py[key]}")
            seen_py[key] = eid
        if e["status"] in {"unsupported", "js-only", "sdk-equivalent"} and not e["notes"]:
            problems.append(f"{eid}: {e['status']} without rationale")
    for r in sorted(routes - set(seen_routes)):
        problems.append(f"route {r} has no inventory entry")
    for x in sorted(exports - set(seen_exports)):
        problems.append(f"client export {x} has no inventory entry")
    for name, fields in inv["types"].items():
        for fname, ftype in fields.items():
            for n in _type_names(ftype):
                if n not in PRIMITIVES and n not in types:
                    problems.append(f"type {name}.{fname}: unknown type {n}")
    return problems


def summary(inv: dict[str, Any], scan: dict[str, Any]) -> dict[str, Any]:
    by_cat: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for e in inv["entries"]:
        by_cat[e["category"]] = by_cat.get(e["category"], 0) + 1
        by_status[e["status"]] = by_status.get(e["status"], 0) + 1
    return {
        "native_routes": len([r for r in scan["routes"] if not r.get("commented_out")]),
        "client_exports": len(scan["client_exports"]),
        "entries": len(inv["entries"]),
        "by_category": by_cat,
        "by_status": by_status,
    }


def main() -> int:
    inv = json.loads((REPO / "contracts" / "api-inventory.json").read_text(encoding="utf-8"))
    scan = json.loads((REPO / "contracts" / "upstream-scan.json").read_text(encoding="utf-8"))
    problems = check(inv, scan)
    for p in problems:
        print("ERROR", p, file=sys.stderr)
    print(json.dumps(summary(inv, scan)))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
