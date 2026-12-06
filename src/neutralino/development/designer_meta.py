"""Designer metadata of the UI contracts: classification, palette category,
insertion skeleton and the editor of every prop kind (F04, spec 05
"Catalogue coverage").

Nothing here repeats prop semantics (kinds, enums, ranges stay in the
contracts). The tables are explicit so a new contract family or prop kind
is a *gap* (``tools/designer_coverage.py --check`` fails) instead of being
classified by accident:

* every family has a palette category and a default class; a type may
  override its class (:data:`CLASS_OVERRIDES`);
* ``unsupported`` types carry a reason and are not insertable;
* every prop kind names the Designer editor that edits it.
"""

from __future__ import annotations

import copy
import itertools
from collections.abc import Mapping
from typing import Any, cast

__all__ = [
    "CLASSES",
    "KIND_EDITORS",
    "classify",
    "coverage",
    "gaps",
]

CLASSES = ("visual", "structural", "behavior", "trusted_code_only", "unsupported")

# family -> (palette category, default class)
FAMILIES: dict[str, tuple[str, str]] = {
    "layout": ("Layout", "structural"),
    "forms": ("Forms", "structural"),
    "navigation": ("Navigation", "visual"),
    "display": ("Data display", "visual"),
    "typography": ("Typography", "visual"),
    "buttons": ("Buttons", "visual"),
    "inputs": ("Inputs", "visual"),
    "inputs-choice": ("Inputs", "visual"),
    "inputs-advanced": ("Inputs", "visual"),
    "dates": ("Dates", "visual"),
    "schedule": ("Schedule", "visual"),
    "feedback": ("Feedback", "visual"),
    "overlays": ("Overlays", "visual"),
    "overlays-extra": ("Overlays", "visual"),
    "charts": ("Charts", "visual"),
    "data": ("Data display", "visual"),
    "editors": ("Editors", "visual"),
    "extensions": ("Media and extensions", "visual"),
    "streaming": ("Streaming", "visual"),
    "terminal": ("Terminal", "visual"),
    "icons": ("Typography", "visual"),
    "misc": ("Advanced", "behavior"),
    "behaviours": ("Behavior", "behavior"),
    "extension": ("Custom code", "trusted_code_only"),
}

# type -> (class, reason). A reason is required for behavior, trusted and
# unsupported types (what the Designer shows instead of a live preview).
CLASS_OVERRIDES: dict[str, tuple[str, str | None]] = {
    # compound parts and part containers arrange other nodes
    "Accordion": ("structural", None),
    "AccordionItem": ("structural", None),
    "Tabs": ("structural", None),
    "TabsList": ("structural", None),
    "TabsPanel": ("structural", None),
    "Stepper": ("structural", None),
    "StepperStep": ("structural", None),
    "Timeline": ("structural", None),
    "TimelineItem": ("structural", None),
    "DataList": ("structural", None),
    "DataListItem": ("structural", None),
    "Carousel": ("structural", None),
    "CarouselSlide": ("structural", None),
    "Menu": ("structural", None),
    "MenuSub": ("structural", None),
    "Menubar": ("structural", None),
    "MenubarMenu": ("structural", None),
    "MenuRadioGroup": ("structural", None),
    "FloatingWindow": ("structural", None),
    "Modal": ("structural", None),
    "Drawer": ("structural", None),
    "Popover": ("structural", None),
    "HoverCard": ("structural", None),
    "Dialog": ("structural", None),
    "Affix": ("structural", None),
    "Divider": ("visual", None),
    "Space": ("visual", None),
    "ToolbarDivider": ("visual", None),
    # misc: real containers and inputs, not behavior
    "Input": ("visual", None),
    "InputWrapper": ("structural", None),
    "OverflowList": ("structural", None),
    "ThemeScope": ("structural", None),
    "ComboboxPopover": ("structural", None),
    # no box of their own: shown as a marker in design mode
    "FocusTrap": ("behavior", "keeps keyboard focus inside its children; no box of its own"),
    "Portal": ("behavior", "renders its children elsewhere in the page"),
    "Transition": ("behavior", "animates its children when 'mounted' changes"),
    "TooltipGroup": ("behavior", "groups tooltips; no box of its own"),
    "Hotkeys": ("behavior", "non-visual keyboard shortcuts of the page"),
    "Notifications": ("behavior", "options of the window's notification host"),
    "Spotlight": ("behavior", "command palette opened by a shortcut"),
    "DropzoneFullScreen": ("behavior", "window-wide drop target shown while files are dragged"),
    "Tour": ("behavior", "guided tour shown over the page when opened"),
    "TourStep": ("behavior", "one step of a Tour"),
    # custom code: the application registers it (add_js_module) or trusts markup
    "CustomComponent": (
        "trusted_code_only",
        "mounts an application-registered JS component; the Designer shows a placeholder",
    ),
    "Html": (
        "trusted_code_only",
        "raw HTML is the application's own trusted markup; edit it in code",
    ),
}

# prop kind -> Designer editor (one per kind; the frontend implements each)
KIND_EDITORS: dict[str, str] = {
    "boolean": "switch",
    "string": "text",
    "size": "size",
    "enum": "select",
    "integer": "integer",
    "number": "number",
    "color": "color",
    "json": "json",
    "date": "date",
    "records": "records",
    "string_list": "string_list",
    "time": "time",
    "dates": "dates",
    "number_list": "number_list",
    "schedule_events": "schedule_events",
    "icon": "icon",
    "any_scalar": "scalar",
    "options": "options",
    "datetime": "datetime",
    "datetimes": "datetimes",
    "url": "url",
}


def classify(contract: Mapping[str, Any]) -> dict[str, Any]:
    """``{class, category, reason?, skeleton?}`` of one contract (raises
    KeyError for an unknown family: a gap)."""
    name = str(contract["name"])
    category, cls = FAMILIES[str(contract.get("family"))]
    reason: str | None = None
    if name in CLASS_OVERRIDES:
        cls, reason = CLASS_OVERRIDES[name]
    out: dict[str, Any] = {"class": cls, "category": category}
    if reason:
        out["reason"] = reason
    skeleton = _skeleton(contract) if cls == "structural" else None
    if skeleton is not None:
        out["skeleton"] = skeleton
    return out


def _skeleton(contract: Mapping[str, Any]) -> dict[str, Any] | None:
    """A ready-to-paste node (ids included; ``paste_nodes`` remaps them) built
    from the contract's first example, when that example has content."""
    examples = cast("list[dict[str, Any]]", contract.get("examples") or [])
    if not examples or not (examples[0].get("children") or examples[0].get("slots")):
        return None
    counter = itertools.count(1)

    def node(e: Mapping[str, Any], ctype: str) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": f"{ctype[:1].lower()}{ctype[1:]}_{next(counter)}",
            "type": ctype,
            "props": copy.deepcopy(dict(e.get("props") or {})),
        }
        kids = cast("list[dict[str, Any]]", e.get("children") or [])
        if kids:
            out["children"] = [node(k, str(k["type"])) for k in kids]
        slots = cast("dict[str, list[dict[str, Any]]]", e.get("slots") or {})
        if slots:
            out["slots"] = {s: [node(k, str(k["type"])) for k in v] for s, v in slots.items()}
        return out

    return node(examples[0], str(contract["name"]))


def gaps(contracts: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """What the tables do not cover: unknown families, prop kinds without an
    editor, overrides naming unknown types or classes, reasons missing."""
    out: list[str] = []
    for name, c in sorted(contracts.items()):
        if c.get("family") not in FAMILIES:
            out.append(f"{name}: family {c.get('family')!r} has no category/class")
        for p in cast("list[dict[str, Any]]", c.get("props") or []):
            if p.get("kind") not in KIND_EDITORS:
                out.append(f"{name}.{p.get('name')}: prop kind {p.get('kind')!r} has no editor")
    for name, (cls, reason) in sorted(CLASS_OVERRIDES.items()):
        if name not in contracts:
            out.append(f"{name}: classified but not a contract type")
        if cls not in CLASSES:
            out.append(f"{name}: unknown class {cls!r}")
        if cls in ("behavior", "trusted_code_only", "unsupported") and not reason:
            out.append(f"{name}: class {cls} needs a reason")
    for fam, (_cat, cls) in sorted(FAMILIES.items()):
        if cls not in CLASSES:
            out.append(f"family {fam}: unknown class {cls!r}")
    return out


def coverage(contracts: Mapping[str, Mapping[str, Any]], digest: str) -> dict[str, Any]:
    """The coverage ledger (``reports/final-cycle/F04/coverage.json``)."""
    problems = gaps(contracts)
    types: dict[str, Any] = {}
    classes: dict[str, int] = dict.fromkeys(CLASSES, 0)
    kinds: dict[str, dict[str, Any]] = {}
    for name, c in sorted(contracts.items()):
        try:
            meta = classify(c)
        except KeyError:
            continue  # reported in problems
        entry = {k: v for k, v in meta.items() if k != "skeleton"}
        entry["skeleton"] = "skeleton" in meta
        entry["examples"] = len(cast("list[Any]", c.get("examples") or []))
        types[name] = entry
        classes[meta["class"]] += 1
        for p in cast("list[dict[str, Any]]", c.get("props") or []):
            kind = str(p.get("kind"))
            k = kinds.setdefault(kind, {"editor": KIND_EDITORS.get(kind), "props": 0})
            k["props"] += 1
    return {
        "contract_digest": digest,
        "types": len(contracts),
        "classes": classes,
        "kinds": dict(sorted(kinds.items())),
        "by_type": types,
        "gaps": problems,
    }
