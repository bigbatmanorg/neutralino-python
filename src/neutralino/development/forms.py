"""Input forms for function parameters (F05 Quick GUI and the Designer).

:func:`form_fields` turns a function descriptor (``discovery.discover``) into
design nodes, one per bindable parameter, each with the binding source that
reads it::

    str            -> TextInput            int / float -> NumberInput (min/max)
    bool           -> Switch (checked)     options / Enum / Literal -> Select
    Path           -> TextInput, convert "path" (intent says file, folder or target)
    date           -> DateInput            datetime -> DateTimePicker
    time           -> TimeInput            list[str] -> TagsInput
    dataclass      -> Fieldset of its fields (a ``fields`` source)
    dict / unknown -> JsonInput, convert "json"
    secret         -> PasswordInput        ``widget`` -> that component

Required parameters get ``required``; optional ones (``X | None``) get
``clearable`` where the input has it. Literal defaults fill the input.
``ctx`` (the call context) and ``*args`` / ``**kw`` get no field; a
parameter whose default is not a literal gets none either, so the function's
own default applies (:attr:`FormField` lists them as ``skipped``).

A path is typed, not picked: the native file dialogs need routes that the
restricted profile of generated projects does not allow, and a browser file
input gives no path.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from .bindings import CONTEXT_PARAMETER, _props_of, annotation_kind  # pyright: ignore[reportPrivateUsage]

__all__ = ["Form", "FormField", "form_fields", "form_for", "label_of", "node_id"]

_ID_CHARS = re.compile(r"[^A-Za-z0-9_-]")
_INTENT_TEXT = {
    "file": "Path of an existing file",
    "directory": "Path of a folder",
    "save_file": "Path of the file to write",
}
_WIDGETS = {
    "str": "TextInput",
    "path": "TextInput",
    "int": "NumberInput",
    "float": "NumberInput",
    "bool": "Switch",
    "date": "DateInput",
    "datetime": "DateTimePicker",
    "time": "TimeInput",
    "list_str": "TagsInput",
}


@dataclass(frozen=True)
class FormField:
    """One parameter's input: ``node`` (a design node, a Fieldset for a
    dataclass) and ``source`` (the binding argument that reads it)."""

    name: str
    node: dict[str, Any]
    source: dict[str, Any]


@dataclass(frozen=True)
class Form:
    fields: list[FormField] = field(default_factory=lambda: [])
    skipped: list[str] = field(default_factory=lambda: [])


def label_of(name: str) -> str:
    """``output_dir`` -> ``Output dir``."""
    text = name.strip("_").replace("_", " ").strip()
    return (text[:1].upper() + text[1:]) if text else name


def node_id(prefix: str, name: str) -> str:
    """A design node id (``[A-Za-z][A-Za-z0-9_-]{0,63}``) from a prefix and a name."""
    out = _ID_CHARS.sub("-", f"{prefix}{name}")
    if not out[:1].isalpha():
        out = f"n{out}"
    return out[:64]


def _options(p: Mapping[str, Any]) -> list[Any] | None:
    c = cast("Mapping[str, Any]", p.get("constraints") or {})
    options = c.get("options")
    return cast("list[Any]", options) if isinstance(options, list) and options else None


def _convert_for(values: Sequence[Any]) -> str | None:
    if all(isinstance(v, bool) for v in values):
        return "bool"
    if all(isinstance(v, int) and not isinstance(v, bool) for v in values):
        return "int"
    if all(isinstance(v, int | float) and not isinstance(v, bool) for v in values):
        return "float"
    return None


def _input(p: Mapping[str, Any], nid: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """(node, source) of one scalar or list parameter."""
    name = str(p["name"])
    kind, optional = annotation_kind(p.get("type"))
    if p.get("structure") == "dataclass":
        kind = "dict"
    options = _options(p)
    widget = p.get("widget")
    props: dict[str, Any] = {"label": label_of(name)}
    convert: str | None = None
    prop = "value"
    if isinstance(widget, str) and _props_of(widget):
        ctype = widget
    elif p.get("secret") is True or p.get("intent") == "secret":
        ctype = "PasswordInput"
    elif options is not None:
        ctype = "Select"
        props["data"] = [{"value": str(o), "label": str(o)} for o in options]
        convert = _convert_for(options)
    elif kind in _WIDGETS:
        ctype = _WIDGETS[kind]
    else:
        ctype = "JsonInput"
        convert = "json"
        props["autosize"] = True
        props["min_rows"] = 2
    if ctype == "TextInput" and kind == "path":
        convert = "path"
        props["description"] = _INTENT_TEXT.get(str(p.get("intent")), "A path")
    known = _props_of(ctype)
    if ctype in ("Switch", "Checkbox"):
        prop = "checked"
    c = cast("Mapping[str, Any]", p.get("constraints") or {})
    if ctype == "NumberInput":
        for k in ("min", "max"):
            if isinstance(c.get(k), int | float) and not isinstance(c.get(k), bool):
                props[k] = c[k]
        if kind == "int":
            props["allow_decimal"] = False
    if "max_length" in known and isinstance(c.get("max_length"), int):
        props["max_length"] = c["max_length"]
    if p.get("required") and "required" in known:
        props["required"] = True
    if optional and "clearable" in known:
        props["clearable"] = True
    if p.get("default_known") and p.get("default") is not None:
        default = p["default"]
        if prop == "checked" and isinstance(default, bool):
            props["checked"] = default
        elif ctype in ("TextInput", "PasswordInput", "Select") and not isinstance(
            default, dict | list
        ):
            props["value"] = str(default)
        elif ctype == "NumberInput" and isinstance(default, int | float):
            props["value"] = default
        elif ctype == "TagsInput" and isinstance(default, list):
            props["value"] = [str(v) for v in cast("list[Any]", default)]
        elif ctype == "JsonInput":
            props["value"] = json.dumps(default, ensure_ascii=False)
    source: dict[str, Any] = {"kind": "component", "node": nid, "property": prop}
    if convert is not None:
        source["transform"] = {"convert": convert}
    return {"id": nid, "type": ctype, "props": props}, source


def _field(p: Mapping[str, Any], prefix: str, depth: int) -> FormField:
    name = str(p["name"])
    nid = node_id(prefix, name)
    nested = cast("list[Mapping[str, Any]]", p.get("fields") or [])
    if p.get("structure") == "dataclass" and nested and depth < 3:
        children: list[dict[str, Any]] = []
        sources: dict[str, Any] = {}
        for f in nested:
            sub = _field(f, f"{nid}-", depth + 1)
            children.append(sub.node)
            sources[sub.name] = sub.source
        node = {
            "id": nid,
            "type": "Fieldset",
            "props": {"legend": label_of(name)},
            "children": children,
        }
        return FormField(name, node, {"kind": "fields", "fields": sources})
    node, source = _input(p, nid)
    return FormField(name, node, source)


def form_fields(descriptor: Mapping[str, Any], *, prefix: str = "in-") -> Form:
    """The inputs of ``descriptor``'s parameters, in parameter order (node
    ids ``<prefix><name>``), and the names of the parameters left unbound."""
    out = Form()
    for p in cast("list[Mapping[str, Any]]", descriptor.get("parameters") or []):
        name = str(p.get("name"))
        kind = p.get("kind")
        if name == CONTEXT_PARAMETER or kind in ("var_positional", "var_keyword"):
            continue
        if not p.get("required") and p.get("default_known") is False and kind != "positional_only":
            out.skipped.append(name)  # the function's own default applies
            continue
        out.fields.append(_field(p, prefix, 0))
    return out


def form_for(descriptor: Mapping[str, Any], *, prefix: str = "in-") -> list[dict[str, Any]]:
    """Just the nodes of :func:`form_fields`."""
    return [f.node for f in form_fields(descriptor, prefix=prefix).fields]
