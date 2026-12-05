"""Close coverage rows with evidence resolved from the real code (P03.07+).

For every row of the selected phases, each frozen target is resolved against
the importable public API and the component contracts:

  ui.Name[.attr]       attribute chain on ``neutralino.ui`` (components must
                       also list the row id in their contract ``sources``)
  Window.x / app.x     attribute on ``ui.Window`` / ``ui.Application``; else
                       app.<ns>.<m> on the core Application via the type of
                       its ``<ns>`` property
  prop:Comp.p          declared prop (contract, common prop or init keyword)
  event:Comp.e         declared event; ``event:Window.e`` -> ``Window.on_e``
  event:name           native runtime event listed in contracts/events.json;
                       a test must reference the quoted name
  asyncio              the standard library (the row's example carries the test)
  neutralino.<X>       attribute of the top-level package (e.g. neutralino.RpcError)
  RpcContext.<attr>    attribute of neutralino.rpc.RpcContext
  renderer-internal    needs a written justification (hooks evidence notes)
  examples/<path>      file must exist and a test must load it (path or quoted stem)
  examples/<dir>/      must hold app.py; a test must name "<parent>/<dir>"

Tests are found by scanning test functions (AST) under tests/ui and
tests/unit/ui for references to each target. A component that has events or
a value needs at least one *native* behaviour test (tests/ui) besides the
generic contract smoke. Rows that pass get ``disposition: implemented`` (or
``internal`` when every target is renderer-internal) with ``public_api``,
``tests`` and ``evidence``; the others are listed as gaps and stay frozen.

    uv run python tools/close_coverage.py --phases P02,P03 [--write] [--check]

``--check`` fails when a closed row no longer resolves or a recorded test
function disappeared (used by tools/check_all.sh).
"""

from __future__ import annotations

import argparse
import ast
import glob
import inspect
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
COVERAGE = REPO / "contracts" / "ui" / "showcase-coverage.json"
CONTRACTS = REPO / "contracts" / "ui" / "components"
HOOKS_EVIDENCE = REPO / "reports" / "consolidation" / "p03" / "hooks-evidence.json"
TEST_GLOBS = ("tests/ui/test_*.py", "tests/unit/ui/test_*.py", "tests/integration/test_*.py")
CLOSED = {"implemented", "internal"}


def _contracts() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for p in sorted(CONTRACTS.glob("*.json")):
        raw = json.loads(p.read_text(encoding="utf-8"))
        comps = raw["components"] if isinstance(raw, dict) else raw
        for c in comps:
            c["_family"] = raw.get("family", p.stem) if isinstance(raw, dict) else p.stem
            out[c["name"]] = c
    return out


@dataclass
class TestIndex:
    """Test functions and their source text, for reference scanning."""

    funcs: dict[str, str] = field(default_factory=dict)  # node id -> source

    @classmethod
    def build(cls) -> TestIndex:
        idx = cls()
        for pattern in TEST_GLOBS:
            for f in sorted(glob.glob(str(REPO / pattern))):
                src = Path(f).read_text(encoding="utf-8")
                rel = Path(f).relative_to(REPO).as_posix()
                for node in ast.walk(ast.parse(src)):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                        node.name.startswith("test_")
                    ):
                        seg = ast.get_source_segment(src, node) or ""
                        idx.funcs[f"{rel}::{node.name}"] = seg
        return idx

    def find(self, rx: re.Pattern[str], *, native_only: bool = False) -> list[str]:
        return sorted(
            k
            for k, s in self.funcs.items()
            if rx.search(s)
            and (not native_only or k.startswith(("tests/ui/", "tests/integration/")))
        )


@dataclass
class Result:
    api: list[str] = field(default_factory=list)
    tests: set[str] = field(default_factory=set)
    gaps: list[str] = field(default_factory=list)
    internal_only: bool = True


def _chain(obj: Any, parts: list[str]) -> bool:
    for p in parts:
        if not hasattr(obj, p):
            return False
        obj = getattr(obj, p)
    return True


def _core_namespace(parts: list[str]) -> tuple[Any, list[str]]:
    """``app.<ns>.<m>`` on the core ``Application`` (or ``AsyncApplication``): resolve ``<ns>``
    through the return annotation of its property (e.g. ``filesystem`` ->
    ``FilesystemApi``, ``windows`` -> ``WindowManager``)."""
    import importlib
    import pkgutil
    import typing

    import neutralino
    import neutralino.api

    props = (
        getattr(c, parts[0], None) for c in (neutralino.Application, neutralino.AsyncApplication)
    )
    prop = next((p for p in props if isinstance(p, property) and p.fget is not None), None)
    if prop is None or prop.fget is None:
        return None, parts
    # The annotations are strings imported under TYPE_CHECKING: resolve them
    # against the SDK's own modules.
    ns: dict[str, Any] = {}
    mods = [f"neutralino.api.{m.name}" for m in pkgutil.iter_modules(neutralino.api.__path__)]
    for name in [*mods, "neutralino.windows", "neutralino.application", "neutralino"]:
        try:
            ns.update(vars(importlib.import_module(name)))
        except ImportError:
            continue
    try:
        ret = typing.get_type_hints(prop.fget, globalns=ns).get("return")
    except Exception:
        return None, parts
    return ret, parts[1:]


def _native_events() -> set[str]:
    data = json.loads((REPO / "contracts/events.json").read_text(encoding="utf-8"))
    return {e["event"] for e in data["events"]}


def _declared_prop(cls: Any, name: str) -> bool:
    props = getattr(cls, "PROPS", {}) or {}
    common = getattr(cls, "_COMMON", {}) or {}
    if name in props or name in common:
        return True
    try:
        return name in inspect.signature(cls.__init__).parameters
    except (TypeError, ValueError):
        return False


def resolve_row(
    row: dict[str, Any],
    ui: Any,
    contracts: dict[str, dict[str, Any]],
    tests: TestIndex,
    hooks: dict[str, Any],
) -> Result:
    r = Result()
    rid = row["id"]
    for t in row["targets"]:
        if t == "renderer-internal":
            note = (hooks.get(rid) or {}).get("notes") or row.get("freeze_notes")
            if not note:
                r.gaps.append(f"{t}: no justification")
            else:
                r.api.append(t)
                r.tests.update((hooks.get(rid) or {}).get("tests", []))
            continue
        r.internal_only = False
        if t == "asyncio":  # the standard library; the row's example carries the test
            r.api.append(t)
            continue
        if t.startswith("event:") and "." not in t:
            name = t.partition(":")[2]
            if name not in _native_events():
                r.gaps.append(f"{t}: not a native runtime event (contracts/events.json)")
                continue
            r.api.append(t)
            found = tests.find(re.compile(rf"[\"']{re.escape(name)}[\"']"))
            if not found:
                r.gaps.append(f"{t}: no test references it")
            r.tests.update(found)
            continue
        if t.startswith("examples/"):
            if not (REPO / t).exists():
                r.gaps.append(f"{t}: missing")
                continue
            if t.endswith("/"):  # an example application directory
                if not (REPO / t / "app.py").is_file():
                    r.gaps.append(f"{t}: no app.py")
                    continue
                # Its name alone ("calendar") is too common; the test names
                # the parent too ("workspace/calendar").
                rx = re.compile(re.escape("/".join(Path(t).parts[-2:])))
            else:
                stem = Path(t).stem
                rx = re.compile(rf"{re.escape(t)}|[\"']{re.escape(stem)}[\"']")
            r.api.append(t)
            found = tests.find(rx)
            if not found:
                r.gaps.append(f"{t}: no test loads it")
            r.tests.update(found)
            continue
        if t.startswith(("prop:", "event:")):
            kind, _, rest = t.partition(":")
            comp, _, member = rest.partition(".")
            if comp == "Window" and kind == "event":
                ok = hasattr(ui.Window, f"on_{member}")
                rx = re.compile(rf"\bon_{re.escape(member)}\b|{re.escape(member)}")
            else:
                cls = getattr(ui, comp, None)
                if cls is None:
                    r.gaps.append(f"{t}: no ui.{comp}")
                    continue
                if kind == "prop":
                    ok = _declared_prop(cls, member)
                    rx = re.compile(rf"\b{re.escape(member)}\s*=")
                else:
                    ok = member in (getattr(cls, "EVENTS", {}) or {})
                    rx = re.compile(rf"\bon_{re.escape(member)}\b")
            if not ok:
                r.gaps.append(f"{t}: not declared")
                continue
            r.api.append(t)
            found = tests.find(rx)
            if comp not in ("Window", "Component", "ValueComponent"):
                comp_rx = re.compile(rf"\bui\.{re.escape(comp)}\b")
                found = [k for k in found if comp_rx.search(tests.funcs[k])]
            if not found:
                r.gaps.append(f"{t}: no test references it")
            r.tests.update(found)
            continue
        m = re.match(r"^(ui|Window|app|neutralino|RpcContext)\.(.+)$", t)
        if not m:
            r.gaps.append(f"{t}: unresolvable target form")
            continue
        root, path = m.groups()
        parts = path.split(".")
        import neutralino
        import neutralino.rpc

        base: Any = {
            "ui": ui,
            "Window": ui.Window,
            "app": ui.Application,
            "neutralino": neutralino,
            "RpcContext": neutralino.rpc.RpcContext,
        }[root]
        if root == "app" and parts[0] == "native" and len(parts) >= 2:
            # ``app.native`` is the core application instance; resolve the
            # namespace through its sync API class.
            import importlib

            mod = importlib.import_module(f"neutralino.api.{parts[1]}")
            base = next(
                (v for k, v in vars(mod).items() if k.startswith("Sync") and k.endswith("Api")),
                None,
            )
            parts = parts[2:]
        if root == "app" and base is ui.Application and not _chain(base, parts):
            base, parts = _core_namespace(parts)
        if base is None or not _chain(base, parts):
            r.gaps.append(f"{t}: not in public API")
            continue
        r.api.append(t)
        name = parts[-1]
        if root == "ui" and parts[0] in contracts:
            c = contracts[parts[0]]
            if len(parts) == 1 and rid not in c.get("sources", []):
                r.gaps.append(f"{t}: contract sources lack {rid}")
            rx = re.compile(rf"\bui\.{re.escape(parts[0])}\b")
            interactive = bool(c.get("events") or c.get("value"))
            native = tests.find(rx, native_only=True)
            r.tests.update(tests.find(rx))
            r.tests.add(
                f"tests/ui/test_contracts_native.py::test_family_examples_render[{c['_family']}]"
            )
            r.tests.add(
                "tests/unit/ui/test_ui_contracts_generic.py::"
                f"test_example_constructs_and_serialises[{parts[0]}[0]]"
            )
            if interactive and not native:
                r.gaps.append(f"{t}: interactive but no native behaviour test")
        else:
            rx = re.compile(rf"\b{re.escape(name)}\b")
            found = tests.find(rx)
            if not found:
                r.gaps.append(f"{t}: no test references it")
            r.tests.update(found)
    return r


def _test_exists(node: str, tests: TestIndex) -> bool:
    base = node.split("[", 1)[0]
    return base in tests.funcs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phases", default="P02,P03")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    phases = set(a.phases.split(","))
    sys.path.insert(0, str(REPO / "src"))
    import neutralino.ui as ui

    cov = json.loads(COVERAGE.read_text(encoding="utf-8"))
    contracts = _contracts()
    tests = TestIndex.build()
    hooks = (
        json.loads(HOOKS_EVIDENCE.read_text(encoding="utf-8"))["rows"]
        if HOOKS_EVIDENCE.exists()
        else {}
    )
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True
    ).stdout.strip()

    errors: list[str] = []
    gaps: dict[str, list[str]] = {}
    closed = 0
    for row in cov["entries"]:
        if a.check and row.get("disposition") in CLOSED:
            res = resolve_row(row, ui, contracts, tests, hooks)
            if res.gaps:
                errors.append(f"{row['id']}: closed but {res.gaps}")
            for node in row.get("tests", []):
                if not _test_exists(node, tests):
                    errors.append(f"{row['id']}: recorded test vanished: {node}")
            continue
        if row["implementation_phase"] not in phases or row["classification"] == "excluded":
            continue
        res = resolve_row(row, ui, contracts, tests, hooks)
        if res.gaps:
            gaps[row["id"]] = res.gaps
            continue
        closed += 1
        if a.write:
            row["disposition"] = "internal" if res.internal_only else "implemented"
            row["public_api"] = res.api
            row["tests"] = sorted(res.tests)
            row["evidence"] = [
                {
                    "tool": "tools/close_coverage.py",
                    "commit": commit,
                    "gate": "uv run pytest tests/unit/ui tests/ui (see reports/consolidation/p03)",
                }
            ]

    if a.check:
        for e in errors:
            print(e, file=sys.stderr)
        n = sum(1 for r in cov["entries"] if r.get("disposition") in CLOSED)
        print(f"closed rows verified: {n}, errors: {len(errors)}")
        return 1 if errors else 0
    for rid, g in sorted(gaps.items()):
        print(f"GAP {rid}: {'; '.join(g)}")
    print(f"phases {sorted(phases)}: closable {closed}, gaps {len(gaps)}")
    if a.write:
        COVERAGE.write_text(
            json.dumps(cov, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
