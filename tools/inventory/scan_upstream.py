"""Scan the pinned upstream checkouts and emit contracts/upstream-scan.json.

The scan is deterministic and purely syntactic. It records:
  * every native route registered in the core router (name, controller, line)
    and the request fields its controller reads from ``input`` (directly via
    ``input["x"]``/``helpers::hasField``/``missingRequiredField`` or through a
    file-local ``__helper(input)``), with the subset it requires;
  * every export of the official client (namespace, name, line, parameter
    names, the payload keys/spreads it sends, native methods it sends);
  * every event name dispatched by the core;
  * every error code string known to the core and the client;
  * every NL_* global emitted by the core or declared by the client;
  * every CLI flag the core maps onto configuration.

Usage:
    uv run python tools/inventory/scan_upstream.py            # write
    uv run python tools/inventory/scan_upstream.py --check    # fail on drift
    uv run python tools/inventory/scan_upstream.py --root DIR --out FILE [--check]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
ROOTS = {"core": REPO / ".upstream" / "core", "client": REPO / ".upstream" / "client"}
OUT = REPO / "contracts" / "upstream-scan.json"


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


_CPP_FUNC = re.compile(r"^[A-Za-z_][\w:<>, ]*?[\s*&]([A-Za-z_]\w*)\s*\(([^()]*?)\)\s*\{", re.M)


def _cpp_functions(text: str) -> dict[str, tuple[str, str]]:
    """Map function name -> (json parameter name, body) for functions taking a json."""
    out: dict[str, tuple[str, str]] = {}
    for m in _CPP_FUNC.finditer(text):
        pm = re.search(r"const json\s*&\s*(\w+)", m.group(2))
        if not pm:
            continue
        depth, i = 1, m.end()
        while depth and i < len(text):
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        out.setdefault(m.group(1), (pm.group(1), text[m.end() : i - 1]))
    return out


def _fields_read(
    funcs: dict[str, tuple[str, str]], name: str, seen: frozenset[str] = frozenset()
) -> tuple[set[str], set[str]]:
    """(fields read, fields required) by ``name`` from its json parameter."""
    param, body = funcs[name]
    v = re.escape(param)
    fields = set(re.findall(rf'\b{v}\["(\w+)"\]', body))
    fields |= set(re.findall(rf'hasField\(\s*{v}\s*,\s*"(\w+)"', body))
    required: set[str] = set()
    for lst in re.findall(
        rf"(?:missingRequiredField|hasRequiredFields)\(\s*{v}\s*,\s*\{{([^}}]*)\}}", body
    ):
        required |= set(re.findall(r'"(\w+)"', lst))
    fields |= required
    # File-local helpers (``__name``) receiving the whole request object.
    for helper in re.findall(rf"\b(__\w+)\(\s*{v}\s*[,)]", body):
        if helper in funcs and helper not in seen and helper != name:
            f, r = _fields_read(funcs, helper, seen | {name})
            fields |= f
            required |= r
    return fields, required


def scan_controller_fields(core: Path, routes: list[dict[str, Any]]) -> None:
    """Annotate each registered route with the request fields its controller reads."""
    cache: dict[str, dict[str, tuple[str, str]]] = {}
    for r in routes:
        if not r.get("controller"):
            continue
        ns, _, func = r["controller"].split("::")
        path = core / "api" / ns / f"{ns}.cpp"
        if ns not in cache:
            cache[ns] = _cpp_functions(_strip_comments(path.read_text(encoding="utf-8")))
        funcs = cache[ns]
        if func not in funcs:
            r["fields"] = None
            r["fields_required"] = None
            continue
        fields, required = _fields_read(funcs, func)
        r["fields"] = sorted(fields)
        r["fields_required"] = sorted(required)


def _ts_params(sig: str) -> list[str]:
    depth, cur, parts = 0, "", []
    for ch in sig:
        if ch in "<({[":
            depth += 1
        elif ch in ">)}]":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    names = []
    for p in parts:
        m = re.match(r"\s*(?:\.\.\.)?(\w+)", p)
        if m:
            names.append(m.group(1))
    return names


def _ts_split(sig: str) -> list[str]:
    """Top-level comma split of a parameter list (``=>`` does not close a bracket)."""
    depth, cur, parts, prev = 0, "", [], ""
    for ch in sig:
        if ch in "<({[":
            depth += 1
        elif ch in ")}]" or (ch == ">" and prev != "="):
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
        prev = ch
    parts.append(cur)
    return parts


def _ts_literal(text: str) -> tuple[bool, Any]:
    """(True, value) for a scalar JS literal (number, string, boolean, null)."""
    t = text.strip()
    if len(t) >= 2 and t[0] == t[-1] == "'" and "'" not in t[1:-1]:
        return True, t[1:-1]
    try:
        value = json.loads(t)
    except ValueError:
        return False, None
    return (True, value) if not isinstance(value, (dict, list)) else (False, None)


def _ts_param_specs(sig: str) -> list[dict[str, Any]]:
    """Per parameter: name, TS type text, optional (``?``, a default or rest)
    and, for a scalar literal default, ``default``."""
    specs: list[dict[str, Any]] = []
    for p in _ts_split(sig):
        m = re.match(
            r"\s*(\.\.\.)?(\w+)\s*(\?)?\s*(?::\s*(.*?))?\s*"
            r"(?:(?<![=!<>])=(?![>=])\s*(.*?))?\s*$",
            p,
            re.S,
        )
        if not m:
            continue
        rest, name, question, typ, default = m.groups()
        spec: dict[str, Any] = {
            "name": name,
            "type": re.sub(r"\s+", " ", typ or "").strip() or None,
            "optional": bool(rest or question or default is not None),
        }
        if rest:
            spec["rest"] = True
        if default is not None:
            ok, value = _ts_literal(default)
            if ok:
                spec["default"] = value
        specs.append(spec)
    return specs


def _payload(body: str) -> dict[str, Any] | None:
    """Keys of the object literal sent with the first sendMessage of a body."""
    m = re.search(r"sendMessage\('[a-z]+\.[A-Za-z]+'\s*(,\s*)?", body)
    if not m:
        return None
    if not m.group(1):
        return {"keys": [], "spreads": []}
    rest = body[m.end() :]
    if not rest.startswith("{"):
        ident = re.match(r"(\w+)", rest)
        return {"keys": [], "spreads": [], "object": ident.group(1) if ident else "?"}
    depth, end = 0, len(rest)
    for pos, ch in enumerate(rest):
        depth += {"{": 1, "}": -1}.get(ch, 0)
        if depth == 0:
            end = pos
            break
    inner = rest[1:end]
    keys: list[str] = []
    spreads: list[str] = []
    depth, start = 0, 0
    items = []
    for j, ch in enumerate(inner + ","):
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        elif ch == "," and depth == 0:
            items.append(inner[start:j].strip())
            start = j + 1
    for it in items:
        if not it:
            continue
        sm = re.match(r"\.\.\.(\w+)", it)
        if sm:
            spreads.append(sm.group(1))
            continue
        km = re.match(r"['\"]?(\w+)['\"]?\s*(?::|$)", it)
        if km:
            keys.append(km.group(1))
    return {"keys": keys, "spreads": spreads}


def scan_routes() -> list[dict[str, Any]]:
    rel = "server/router.cpp"
    routes: list[dict[str, Any]] = []
    in_map = False
    for no, line in enumerate(_lines(ROOTS["core"] / rel), 1):
        if "methodMap = {" in line:
            in_map = True
            continue
        if in_map and line.startswith("};"):
            break
        if not in_map:
            continue
        m = re.match(r'\s*\{"([a-z]+)\.([A-Za-z]+)",\s*([a-z]+)::controllers::(\w+)\}', line)
        if m:
            routes.append(
                {
                    "route": f"{m.group(1)}.{m.group(2)}",
                    "namespace": m.group(1),
                    "controller": f"{m.group(3)}::controllers::{m.group(4)}",
                    "source": f"{rel}:{no}",
                }
            )
        elif re.match(r'\s*//\s*\{"', line):
            cm = re.search(r'\{"([a-z]+\.[A-Za-z]+)"', line)
            if cm:
                routes.append(
                    {
                        "route": cm.group(1),
                        "namespace": cm.group(1).split(".")[0],
                        "controller": None,
                        "source": f"{rel}:{no}",
                        "commented_out": True,
                    }
                )
    return routes


def scan_client_exports() -> list[dict[str, Any]]:
    exports: list[dict[str, Any]] = []
    index = (ROOTS["client"] / "src/index.ts").read_text(encoding="utf-8")
    modules = re.findall(r"export \* as (\w+) from '\./api/(\w+)'", index)
    for ns, mod in modules:
        rel = f"src/api/{mod}.ts"
        text = (ROOTS["client"] / rel).read_text(encoding="utf-8")
        lines = text.splitlines()
        func_starts: list[tuple[str, int]] = []
        for no, line in enumerate(lines, 1):
            m = re.match(r"export (?:async )?function (\w+)\s*\(", line)
            if m:
                func_starts.append((m.group(1), no))
            m2 = re.match(r"export \{ (\w+) as (\w+) \}", line)
            if m2:
                # alias export, e.g. __delete as delete
                for i, (fname, fno) in enumerate(func_starts):
                    if fname == m2.group(1):
                        func_starts[i] = (m2.group(2), fno)
        # functions defined without export but re-exported via alias
        for no, line in enumerate(lines, 1):
            m = re.match(r"function (\w+)\s*\(", line)
            if m and re.search(rf"export \{{ {m.group(1)} as (\w+) \}}", text):
                alias = re.search(rf"export \{{ {m.group(1)} as (\w+) \}}", text)
                assert alias
                func_starts.append((alias.group(1), no))
        func_starts.sort(key=lambda p: p[1])
        for idx, (name, start) in enumerate(func_starts):
            end = func_starts[idx + 1][1] - 1 if idx + 1 < len(func_starts) else len(lines)
            body = "\n".join(lines[start - 1 : end])
            sends = re.findall(r"sendMessage\('([a-z]+\.[A-Za-z]+)'", body)
            delegates = sorted(set(re.findall(r"\b(os|filesystem|websocket)\.(\w+)\(", body)))
            sig = re.match(r"[^(]*\(([^)]*)\)", body.replace("\n", " "))
            exports.append(
                {
                    "export": f"{ns}.{name}",
                    "namespace": ns,
                    "name": name,
                    "source": f"{rel}:{start}",
                    "params": _ts_params(sig.group(1)) if sig else [],
                    "param_specs": _ts_param_specs(sig.group(1)) if sig else [],
                    "payload": _payload(body) if len(set(sends)) == 1 else None,
                    "native_methods": sorted(set(sends)),
                    "delegates": [f"{a}.{b}" for a, b in delegates],
                    "uses_fetch": "fetch(" in body,
                    "uses_dom": bool(re.search(r"\bdocument\.|HTMLElement|addEventListener", body)),
                    "base64_decode": "base64ToBytesArray(" in body,
                    "base64_encode": "arrayBufferToBase64(" in body,
                }
            )
        # re-exports from browser/events
        if "export * from '../browser/events'" in text:
            btext = (
                (ROOTS["client"] / "src/browser/events.ts").read_text(encoding="utf-8").splitlines()
            )
            for no, line in enumerate(btext, 1):
                m = re.match(r"export function (\w+)\s*\(", line)
                if m:
                    exports.append(
                        {
                            "export": f"{ns}.{m.group(1)}",
                            "namespace": ns,
                            "name": m.group(1),
                            "source": f"src/browser/events.ts:{no}",
                            "params": [],
                            "param_specs": [],
                            "payload": None,
                            "native_methods": [],
                            "delegates": [],
                            "uses_fetch": False,
                            "uses_dom": True,
                            "base64_decode": False,
                            "base64_encode": False,
                        }
                    )
    m = re.search(r"export \{ init \} from '\./api/init'", index)
    if m:
        lines = _lines(ROOTS["client"] / "src/api/init.ts")
        no = next(i for i, ln in enumerate(lines, 1) if ln.startswith("export function init"))
        exports.append(
            {
                "export": "init",
                "namespace": "init",
                "name": "init",
                "source": f"src/api/init.ts:{no}",
                "params": [],
                "param_specs": [],
                "payload": None,
                "native_methods": [],
                "delegates": ["websocket.init"],
                "uses_fetch": False,
                "uses_dom": True,
                "base64_decode": False,
                "base64_encode": False,
            }
        )
    return sorted(exports, key=lambda e: e["export"])


def scan_events() -> list[dict[str, Any]]:
    found: dict[str, list[str]] = {}
    for path in sorted(ROOTS["core"].glob("**/*.cpp")):
        rel = path.relative_to(ROOTS["core"]).as_posix()
        if rel.startswith(("lib/", "bin/", "spec/")):
            continue
        for no, line in enumerate(_lines(path), 1):
            for m in re.finditer(r'(?:events::)?dispatch\w*\(\s*"(\w+)"', line):
                found.setdefault(m.group(1), []).append(f"core:{rel}:{no}")
    for path in sorted((ROOTS["client"] / "src").glob("**/*.ts")):
        rel = path.relative_to(ROOTS["client"]).as_posix()
        for no, line in enumerate(_lines(path), 1):
            for m in re.finditer(r"events\.dispatch\('(\w+)'", line):
                found.setdefault(m.group(1), []).append(f"client:{rel}:{no}")
    typed = re.findall(
        r"'(\w+)'", (ROOTS["client"] / "src/types/events.ts").read_text(encoding="utf-8")
    )
    for t in typed:
        found.setdefault(t, []).append("client:src/types/events.ts (Builtin type)")
    return [{"event": k, "sources": v} for k, v in sorted(found.items())]


def scan_errors() -> list[dict[str, Any]]:
    out: dict[str, list[str]] = {}
    for no, line in enumerate(_lines(ROOTS["core"] / "errors.cpp"), 1):
        m = re.search(r'return "(NE_[A-Z]{2}_[A-Z]+)";', line)
        if m:
            out.setdefault(m.group(1), []).append(f"core:errors.cpp:{no}")
    for path in sorted((ROOTS["client"] / "src").glob("**/*.ts")):
        rel = path.relative_to(ROOTS["client"]).as_posix()
        for no, line in enumerate(_lines(path), 1):
            for m in re.finditer(r"'(NE_[A-Z]{2}_[A-Z]+)'", line):
                out.setdefault(m.group(1), []).append(f"client:{rel}:{no}")
    return [{"code": k, "sources": v} for k, v in sorted(out.items())]


def scan_globals() -> list[dict[str, Any]]:
    out: dict[str, list[str]] = {}
    for no, line in enumerate(_lines(ROOTS["core"] / "settings.cpp"), 1):
        for m in re.finditer(r"var (NL_\w+)=", line):
            out.setdefault(m.group(1), []).append(f"core:settings.cpp:{no}")
        if 'jsSnippet += "var NL_" + it.key()' in line:
            out.setdefault("NL_<globalVariables key>", []).append(f"core:settings.cpp:{no}")
    for no, line in enumerate(_lines(ROOTS["client"] / "src/index.ts"), 1):
        m = re.match(r"\s+(NL_\w+):", line)
        if m:
            out.setdefault(m.group(1), []).append(f"client:src/index.ts:{no}")
    for path in sorted((ROOTS["client"] / "src").glob("**/*.ts")):
        rel = path.relative_to(ROOTS["client"]).as_posix()
        for no, line in enumerate(_lines(path), 1):
            for m in re.finditer(r"window\.(NL_\w+)\s*=", line):
                out.setdefault(m.group(1), []).append(f"client-sets:{rel}:{no}")
    return [{"global": k, "sources": v} for k, v in sorted(out.items())]


def scan_cli_flags() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for no, line in enumerate(_lines(ROOTS["core"] / "settings.cpp"), 1):
        m = re.match(r'\s*\{"(--[a-z-]+)", \{"([^"]+)", "(\w+)"\}\}', line)
        if m:
            out.append(
                {
                    "flag": m.group(1),
                    "config_pointer": m.group(2),
                    "type": m.group(3),
                    "source": f"settings.cpp:{no}",
                }
            )
        m2 = re.search(r'cliArg\.key == "(--[a-z-]+)"', line)
        if m2:
            out.append(
                {
                    "flag": m2.group(1),
                    "config_pointer": None,
                    "type": "special",
                    "source": f"settings.cpp:{no}",
                }
            )
    return out


def scan_config_keys() -> list[dict[str, Any]]:
    keys: dict[str, list[str]] = {}
    for path in sorted(ROOTS["core"].glob("**/*.cpp")):
        rel = path.relative_to(ROOTS["core"]).as_posix()
        if rel.startswith(("lib/", "bin/", "spec/")):
            continue
        for no, line in enumerate(_lines(path), 1):
            for m in re.finditer(r'getOptionForCurrentMode\("(\w+)"\)', line):
                keys.setdefault(m.group(1), []).append(f"{rel}:{no}")
            for m in re.finditer(r'options\["(\w+)"\]', line):
                keys.setdefault(m.group(1), []).append(f"{rel}:{no}")
    return [{"key": k, "sources": v} for k, v in sorted(keys.items())]


def build() -> dict[str, Any]:
    routes = scan_routes()
    scan_controller_fields(ROOTS["core"], routes)
    return {
        "generator": "tools/inventory/scan_upstream.py",
        "core_root": ".upstream/core",
        "client_root": ".upstream/client",
        "routes": routes,
        "client_exports": scan_client_exports(),
        "events": scan_events(),
        "errors": scan_errors(),
        "globals": scan_globals(),
        "cli_flags": scan_cli_flags(),
        "config_keys": scan_config_keys(),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--root", type=Path, help="upstream root holding core/ and client/")
    ap.add_argument("--out", type=Path, help="scan file to write or check")
    args = ap.parse_args()
    if args.root:
        ROOTS["core"], ROOTS["client"] = args.root / "core", args.root / "client"
    out: Path = args.out or OUT
    data = build()
    text = json.dumps(data, indent=2) + "\n"
    if args.check:
        if not out.exists() or out.read_text(encoding="utf-8") != text:
            print("upstream-scan.json drifted from pinned sources", file=sys.stderr)
            return 1
        print("upstream scan matches")
        return 0
    out.write_text(text, encoding="utf-8", newline="\n")
    r = data["routes"]
    print(
        f"routes={len([x for x in r if not x.get('commented_out')])} "
        f"client_exports={len(data['client_exports'])} events={len(data['events'])} "
        f"errors={len(data['errors'])} globals={len(data['globals'])} "
        f"cli_flags={len(data['cli_flags'])} config_keys={len(data['config_keys'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
