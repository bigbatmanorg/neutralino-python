"""Generate typed UI component wrappers from contracts/ui/components/*.json.

Outputs (deterministic; ``--check`` fails on drift):
  src/neutralino/ui/components/_generated.py   typed Python classes
  src/neutralino/_data/ui/contracts.json       bundled contract registry
  renderer/src/generated/contracts.ts          renderer registry (same data)

Run: uv run python tools/generate_ui.py [--check]
"""

from __future__ import annotations

import argparse
import json
import keyword
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "contracts" / "ui" / "components"
OUT_PY = REPO / "src" / "neutralino" / "ui" / "components" / "_generated.py"
OUT_JSON = REPO / "src" / "neutralino" / "_data" / "ui" / "contracts.json"
OUT_TS = REPO / "renderer" / "src" / "generated" / "contracts.ts"

SCHEMA_VERSION = 1
BASES = {
    "Component": "Component",
    "Container": "_ContainerBase",  # aliased: ui.Container is also a component
    "ValueComponent": "ValueComponent",
    "ValueContainer": "ValueContainer",
    "OverlayComponent": "OverlayComponent",
    "FormComponent": "FormComponent",
    "HotkeysBase": "HotkeysBase",
    "TableComponent": "TableComponent",
    "ChartComponent": "ChartComponent",
    "CustomBase": "CustomBase",
}
KINDS = {
    "string": "str",
    "color": "str",
    "icon": "str",
    "url": "str",
    "number": "float",
    "integer": "int",
    "boolean": "bool",
    "size": "str | float",
    "any_scalar": "str | float | bool",
    "json": "JSONValue",
    "string_list": "Sequence[str]",
    "number_list": "Sequence[float]",
    "options": "Sequence[str | Option]",
    "date": "str | datetime.date",
    "datetime": "str | datetime.datetime",
    "time": "str | datetime.time",
    "dates": "str | datetime.date | Sequence[str | datetime.date | None]",
    "datetimes": "str | datetime.datetime | Sequence[str | datetime.datetime | None]",
    "schedule_events": "Sequence[ScheduleEvent | Mapping[str, JSONValue]]",
    "records": "Sequence[Mapping[str, JSONValue]]",
    "style": "Mapping[str, str | float]",
}
EVENT_CLASSES = {
    "Event",
    "ChangeEvent",
    "SubmitEvent",
    "TableEvent",
    "RowActionEvent",
    "ScheduleRangeEvent",
    "ScheduleEventChange",
    "ScheduleSlotEvent",
    "DropEvent",
    "EmojiEvent",
    "ReorderEvent",
    "SpotlightActionEvent",
}
NAME_RE = re.compile(r"^[A-Z][A-Za-z0-9]{1,40}$")
PY_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
TOP_KEYS = {
    "name",
    "family",
    "base",
    "description",
    "renderer",
    "positional",
    "props",
    "slots",
    "children",
    "events",
    "value",
    "sources",
    "since",
    "aliases",
    "examples",
    "a11y",
    "platform",
    "unsupported",
    "python_only",
    "commands",
    "status",
}
PROP_KEYS = {
    "name",
    "kind",
    "wire",
    "values",
    "nullable",
    "doc",
    "min",
    "max",
    "max_items",
    "default_doc",
}


def camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(p[:1].upper() + p[1:] for p in rest)


def load() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for f in sorted(SRC.glob("*.json")):
        data = json.loads(f.read_text("utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
            raise SystemExit(f"{f}: schema_version {SCHEMA_VERSION} required")
        for c in data["components"]:
            validate(c, f.name)
            if c["name"] in seen:
                raise SystemExit(f"{f}: duplicate component {c['name']}")
            seen.add(c["name"])
            c.setdefault("family", data.get("family", f.stem))
            out.append(normalize(c))
    out.sort(key=lambda c: c["name"])
    return out


def validate(c: dict[str, Any], where: str) -> None:
    name = c.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise SystemExit(f"{where}: invalid component name {name!r}")
    unknown = set(c) - TOP_KEYS
    if unknown:
        raise SystemExit(f"{where}:{name}: unknown keys {sorted(unknown)}")
    if c.get("base", "Component") not in BASES:
        raise SystemExit(f"{where}:{name}: unknown base {c.get('base')}")
    if not isinstance(c.get("description"), str) or not c["description"]:
        raise SystemExit(f"{where}:{name}: description required")
    if not isinstance(c.get("renderer"), dict) or "adapter" not in c["renderer"]:
        raise SystemExit(f"{where}:{name}: renderer.adapter required")
    names: set[str] = set()
    for p in c.get("props", []):
        bad = set(p) - PROP_KEYS
        if bad:
            raise SystemExit(f"{where}:{name}.{p.get('name')}: unknown prop keys {sorted(bad)}")
        pn = p.get("name")
        if not isinstance(pn, str) or not PY_RE.fullmatch(pn) or keyword.iskeyword(pn):
            raise SystemExit(f"{where}:{name}: invalid prop name {pn!r}")
        if pn in names or pn in {
            "visible",
            "classes",
            "styles",
            "aria_label",
            "visible_from",
            "hidden_from",
            "id",
            "children",
            "validator",
            "sync",
            "provider",
            "validate",
        }:
            raise SystemExit(f"{where}:{name}: duplicate/reserved prop {pn}")
        names.add(pn)
        if p.get("kind") not in KINDS and p.get("kind") != "enum":
            raise SystemExit(f"{where}:{name}.{pn}: unknown kind {p.get('kind')}")
        if p.get("kind") == "enum" and not p.get("values"):
            raise SystemExit(f"{where}:{name}.{pn}: enum needs values")
    for s in c.get("slots", []):
        if not PY_RE.fullmatch(s.get("name", "")) or s["name"] in names:
            raise SystemExit(f"{where}:{name}: invalid slot {s}")
    for e in c.get("events", []):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", e.get("name", "")):
            raise SystemExit(f"{where}:{name}: invalid event {e}")
        if e.get("class", "Event") not in EVENT_CLASSES:
            raise SystemExit(f"{where}:{name}: unknown event class {e.get('class')}")
        bad_e = set(e) - {"name", "class", "always", "react", "payload", "doc"}
        if bad_e:
            raise SystemExit(f"{where}:{name}.{e['name']}: unknown event keys {sorted(bad_e)}")
        pl = e.get("payload")
        if pl is not None:
            if set(pl) - {"kind", "nullable", "values", "extract", "min", "max", "max_items"}:
                raise SystemExit(f"{where}:{name}.{e['name']}: bad payload {pl}")
            if pl.get("kind") not in KINDS and pl.get("kind") != "enum":
                raise SystemExit(f"{where}:{name}.{e['name']}: unknown payload kind")
            if pl.get("extract", "arg0") not in EXTRACTS:
                raise SystemExit(f"{where}:{name}.{e['name']}: unknown extract {pl.get('extract')}")
    validate_renderer(c, where, names)
    validate_examples(c, where, names)
    for pos in c.get("positional", []):
        if pos not in names:
            raise SystemExit(f"{where}:{name}: positional {pos} is not a prop")
    if c.get("value"):
        v = c["value"]
        if v.get("prop") not in names:
            raise SystemExit(f"{where}:{name}: value.prop must be a declared prop")
        if v.get("sync", "change") not in ("change", "debounce", "blur"):
            raise SystemExit(f"{where}:{name}: value.sync must be change|debounce|blur")
    if c.get("base") in ("ValueComponent", "ValueContainer") and not c.get("value"):
        raise SystemExit(f"{where}:{name}: value components need a value spec")


COMMON_PROPS = ("visible", "classes", "styles", "aria_label", "visible_from", "hidden_from")
EXTRACTS = {"arg0", "target.value", "target.checked", "arg0.length"}
EXAMPLE_KEYS = {"title", "props", "children", "slots", "text"}


def validate_renderer(c: dict[str, Any], where: str, names: set[str]) -> None:
    """``renderer.compose``: ordered ``[wrapper | null, slot]`` children (compound parts)."""
    slots = {s["name"] for s in c.get("slots", [])} | {"children"}
    for item in c["renderer"].get("compose", []):
        if not (isinstance(item, list) and len(item) == 2):
            raise SystemExit(f"{where}:{c['name']}: compose items are [wrapper, slot]")
        w, s = item
        if w is not None and not (isinstance(w, str) and NAME_RE.fullmatch(w)):
            raise SystemExit(f"{where}:{c['name']}: bad compose wrapper {w!r}")
        if s not in slots:
            raise SystemExit(f"{where}:{c['name']}: compose slot {s!r} not declared")


def _validate_example_node(n: Any, where: str) -> None:
    if not isinstance(n, dict) or not isinstance(n.get("type"), str):
        raise SystemExit(f"{where}: example child needs a type")
    if set(n) - {"type", "props", "children", "slots"}:
        raise SystemExit(f"{where}: unknown example child keys {sorted(set(n))}")
    for k in n.get("children", []):
        _validate_example_node(k, where)
    for ks in n.get("slots", {}).values():
        for k in ks:
            _validate_example_node(k, where)


def validate_examples(c: dict[str, Any], where: str, names: set[str]) -> None:
    """``examples``: constructor props (+ children/slots) used by the generic smoke tests."""
    ex = c.get("examples", [])
    if not isinstance(ex, list):
        raise SystemExit(f"{where}:{c['name']}: examples must be a list")
    slot_names = {s["name"] for s in c.get("slots", [])}
    for e in ex:
        if not isinstance(e, dict) or set(e) - EXAMPLE_KEYS:
            raise SystemExit(f"{where}:{c['name']}: bad example {e}")
        for k in e.get("props", {}):
            if k not in names and not (k.startswith("on_") or k in COMMON_PROPS):
                raise SystemExit(f"{where}:{c['name']}: example prop {k} not declared")
        for s, kids in e.get("slots", {}).items():
            if s not in slot_names:
                raise SystemExit(f"{where}:{c['name']}: example slot {s} not declared")
            for k in kids:
                _validate_example_node(k, f"{where}:{c['name']}")
        for k in e.get("children", []):
            _validate_example_node(k, f"{where}:{c['name']}")


def normalize(c: dict[str, Any]) -> dict[str, Any]:
    c = json.loads(json.dumps(c))
    c.setdefault("base", "Component")
    c.setdefault("positional", [])
    c.setdefault("props", [])
    c.setdefault("slots", [])
    c.setdefault("events", [])
    c.setdefault(
        "children",
        c["base"] in ("Container", "OverlayComponent", "FormComponent", "ValueContainer"),
    )
    c.setdefault("sources", [])
    c.setdefault("since", "0.2.0")
    for p in c["props"]:
        p.setdefault("wire", camel(p["name"]))
        p.setdefault("nullable", False)
    return c


# ------------------------------------------------------------------- Python
def py_type(p: dict[str, Any]) -> str:
    if p["kind"] == "enum":
        t = "Literal[" + ", ".join(json.dumps(v) for v in p["values"]) + "]"
    else:
        t = KINDS[p["kind"]]
    return t


def py_opt(p: dict[str, Any]) -> str:
    """Annotation of an optional argument/property: ``T | Unset [| None]``."""
    return py_type(p) + " | Unset" + (" | None" if p.get("nullable") else "")


def gen_py(comps: list[dict[str, Any]]) -> str:
    lines: list[str] = [
        '"""GENERATED by tools/generate_ui.py from contracts/ui/components. Do not edit."""',
        "",
        "# ruff: noqa: E501",
        "from __future__ import annotations",
        "",
        "import datetime",
        "from collections.abc import Callable, Mapping, Sequence",
        "from typing import Any, ClassVar, Literal",
        "",
        "from ...types import UNSET, JSONValue, Unset",
        "from .._bases import "
        + ", ".join(
            sorted(
                {
                    *(
                        BASES[c["base"]]
                        for c in comps
                        if c["base"] not in ("Component", "Container")
                    ),
                    "Provider",
                    "SyncPolicy",
                    "Validator",
                }
            )
        ),
        "from .._component import Breakpoint, Component, EventSpec, Prop, PropSpec",
        "from .._component import Container as _ContainerBase",
        "from .._events import (",
        "    ChangeEvent,",
        "    DropEvent,",
        "    EmojiEvent,",
        "    Event,",
        "    Handler,",
        "    ReorderEvent,",
        "    RowActionEvent,",
        "    ScheduleEventChange,",
        "    ScheduleRangeEvent,",
        "    ScheduleSlotEvent,",
        "    SpotlightActionEvent,",
        "    SubmitEvent,",
        "    TableEvent,",
        ")",
        "from .._schedule import ScheduleEvent",
        "from ._types import Option",
        "",
        "__all__ = [" + ", ".join(json.dumps(c["name"]) for c in comps) + "]",
        "",
        "_ = (datetime, Mapping, Sequence, JSONValue, Option, Any, Callable, Validator, Provider, SyncPolicy)",
        "_E = (ChangeEvent, Event, RowActionEvent, SubmitEvent, TableEvent, ScheduleEvent)",
        "_S = (ScheduleEventChange, ScheduleRangeEvent, ScheduleSlotEvent)",
        "_X = (DropEvent, EmojiEvent, ReorderEvent, SpotlightActionEvent)",
        "",
    ]
    for c in comps:
        lines += gen_class(c)
    return "\n".join(lines).rstrip() + "\n"


def gen_class(c: dict[str, Any]) -> list[str]:
    base = BASES[c["base"]]
    props = c["props"]
    by = {p["name"]: p for p in props}
    lines = ["", "", f"class {c['name']}({base}):"]
    doc = c["description"].strip().replace('"""', "'''")
    lines.append(f'    """{doc}')
    if c["sources"]:
        lines.append("")
        lines.append(
            "    Covers: "
            + ", ".join(c["sources"][:12])
            + (" ..." if len(c["sources"]) > 12 else "")
        )
    lines.append('    """')
    lines.append("")
    lines.append(f"    TYPE: ClassVar[str] = {json.dumps(c['name'])}")
    lines.append("    PROPS: ClassVar[Mapping[str, PropSpec]] = {")
    for p in props:
        args = [json.dumps(p["name"]), json.dumps(p["wire"]), json.dumps(p["kind"])]
        if p.get("nullable"):
            args.append("nullable=True")
        if p.get("values"):
            args.append("values=(" + ", ".join(json.dumps(v) for v in p["values"]) + ",)")
        if p.get("min") is not None:
            args.append(f"minimum={p['min']!r}")
        if p.get("max") is not None:
            args.append(f"maximum={p['max']!r}")
        if p.get("max_items") is not None:
            args.append(f"max_items={p['max_items']!r}")
        lines.append(f"        {json.dumps(p['name'])}: PropSpec({', '.join(args)}),")
    lines.append("    }")
    lines.append("    EVENTS: ClassVar[Mapping[str, EventSpec]] = {")
    for e in c["events"]:
        always = ", always=True" if e.get("always") else ""
        pl = e.get("payload")
        if pl is not None:
            pargs = ['"value"', '"value"', json.dumps(pl["kind"])]
            if pl.get("nullable"):
                pargs.append("nullable=True")
            if pl.get("values"):
                pargs.append("values=(" + ", ".join(json.dumps(v) for v in pl["values"]) + ",)")
            for key, kw in (("min", "minimum"), ("max", "maximum"), ("max_items", "max_items")):
                if pl.get(key) is not None:
                    pargs.append(f"{kw}={pl[key]!r}")
            always += f", payload=PropSpec({', '.join(pargs)})"
        lines.append(
            f"        {json.dumps(e['name'])}: EventSpec({json.dumps(e['name'])}, {json.dumps(e.get('class', 'Event'))}{always}),"
        )
    lines.append("    }")
    lines.append(
        f"    SLOTS: ClassVar[tuple[str, ...]] = ({''.join(json.dumps(s['name']) + ', ' for s in c['slots'])})"
    )
    lines.append(f"    CHILDREN: ClassVar[bool] = {bool(c['children'])}")
    if c.get("value"):
        v = c["value"]
        lines.append(f"    VALUE_PROP: ClassVar[str] = {json.dumps(v['prop'])}")
        lines.append(f"    CHANGE_EVENT: ClassVar[str] = {json.dumps(v.get('event', 'change'))}")
        lines.append(f"    SYNC: ClassVar[str] = {json.dumps(v.get('sync', 'change'))}")
    lines.append("")
    # descriptors
    for p in props:
        lines.append(f"    {p['name']}: Prop[{py_opt(p)}] = Prop({json.dumps(p['name'])})")
        if p.get("doc"):
            lines.append(f'    """{p["doc"].replace(chr(34) * 3, "")}"""')
    lines.append("")
    # __init__
    sig = ["        self,"]
    for pos in c["positional"]:
        sig.append(f"        {pos}: {py_opt(by[pos])} = UNSET,")
    sig.append("        *,")
    for p in props:
        if p["name"] in c["positional"]:
            continue
        sig.append(f"        {p['name']}: {py_opt(p)} = UNSET,")
    for s in c["slots"]:
        if s.get("multiple"):
            sig.append(f"        {s['name']}: Component | Sequence[Component] | None = None,")
        else:
            sig.append(f"        {s['name']}: Component | None = None,")
    if c["children"]:
        sig.append("        children: Sequence[Component] | None = None,")
    for e in c["events"]:
        cls = e.get("class", "Event")
        etype = f"{cls}[Any]" if cls == "ChangeEvent" else cls
        sig.append(f"        on_{e['name']}: Handler[{etype}] | None = None,")
    extra_kw: list[str] = []
    if c["base"] in ("ValueComponent", "ValueContainer"):
        sig.append("        validator: Validator | None = None,")
        extra_kw.append("validator=validator")
        sig.append("        sync: SyncPolicy | Unset = UNSET,")
        extra_kw.append("sync=sync")
    if c["base"] == "FormComponent":
        sig.append("        validate: Callable[[dict[str, Any]], Any] | None = None,")
        extra_kw.append("validate=validate")
    if c["base"] == "TableComponent":
        sig.append("        provider: Provider | None = None,")
        extra_kw.append("provider=provider")
    sig += [
        "        visible: bool | Unset = UNSET,",
        "        classes: str | Sequence[str] | Unset = UNSET,",
        "        styles: Mapping[str, str | int | float] | Unset = UNSET,",
        "        aria_label: str | Unset = UNSET,",
        "        visible_from: Breakpoint | Unset = UNSET,",
        "        hidden_from: Breakpoint | Unset = UNSET,",
    ]
    lines.append("    def __init__(")
    lines += sig
    lines.append("    ) -> None:")
    lines.append("        super().__init__(")
    lines.append(
        "            props={"
        + ", ".join(f"{json.dumps(p['name'])}: {p['name']}" for p in props)
        + "},"
    )
    if c["slots"]:
        lines.append(
            "            slots={"
            + ", ".join(f"{json.dumps(s['name'])}: {s['name']}" for s in c["slots"])
            + "},"
        )
    lines.append(
        "            handlers={"
        + ", ".join(f"{json.dumps(e['name'])}: on_{e['name']}" for e in c["events"])
        + "},"
    )
    if c["children"]:
        lines.append("            children=children,")
    for kw in extra_kw:
        lines.append(f"            {kw},")
    lines.append("            visible=visible,")
    lines.append("            classes=classes,")
    lines.append("            styles=styles,")
    lines.append("            aria_label=aria_label,")
    lines.append("            visible_from=visible_from,")
    lines.append("            hidden_from=hidden_from,")
    lines.append("        )")
    return lines


# --------------------------------------------------------------- JSON / TS
def registry(comps: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schema_version": SCHEMA_VERSION, "components": comps}


def gen_ts(comps: list[dict[str, Any]]) -> str:
    slim = []
    for c in comps:
        slim.append(
            {
                "name": c["name"],
                "renderer": c["renderer"],
                "props": {p["wire"]: {"kind": p["kind"], "py": p["name"]} for p in c["props"]},
                "slots": [s["name"] for s in c["slots"]],
                "children": c["children"],
                "events": {e["name"]: e.get("react", "") for e in c["events"]},
                "payloads": {
                    e["name"]: e["payload"].get("extract", "arg0")
                    for e in c["events"]
                    if e.get("payload") is not None
                },
                "value": c.get("value"),
            }
        )
    body = json.dumps(slim, indent=1, sort_keys=True)
    return (
        "// GENERATED by tools/generate_ui.py from contracts/ui/components. Do not edit.\n"
        "import type { ContractEntry } from '../contracts-types';\n\n"
        f"export const CONTRACTS: ContractEntry[] = {body};\n"
    )


def ruff_format(text: str) -> str:
    """Format generated Python with the project's ruff (deterministic)."""
    import subprocess

    p = subprocess.run(
        [sys.executable, "-m", "ruff", "format", "--stdin-filename", str(OUT_PY), "-"],
        input=text,
        capture_output=True,
        text=True,
        cwd=REPO,
        check=True,
    )
    return p.stdout


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    comps = load()
    outputs = {
        OUT_PY: ruff_format(gen_py(comps)),
        OUT_JSON: json.dumps(registry(comps), indent=1, sort_keys=True) + "\n",
        OUT_TS: gen_ts(comps),
    }
    drift = []
    for path, text in outputs.items():
        current = path.read_text("utf-8") if path.exists() else None
        if current != text:
            drift.append(path)
            if not args.check:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, "utf-8", newline="\n")
    if args.check and drift:
        for p in drift:
            print(f"out of date: {p.relative_to(REPO)}", file=sys.stderr)
        print("run: uv run python tools/generate_ui.py", file=sys.stderr)
        return 1
    print(
        f"generated UI contracts: {len(comps)} components" + (" (no changes)" if not drift else "")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
