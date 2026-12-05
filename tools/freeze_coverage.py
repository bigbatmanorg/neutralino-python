"""P01.02: merge the coverage-freeze parts into the frozen contracts.

Inputs (reviewed parts, written by the freeze pass):
  reports/consolidation/p01/freeze/{core-extensions,hooks-native-patterns,ui-blocks}.json
  reports/consolidation/p01/freeze/{upstream-exports,blocks-catalogue}.json
Outputs:
  contracts/ui/showcase-coverage.json  (adds frozen fields; ids, titles, hashes unchanged)
  contracts/ui/upstream-exports.json   (every pinned export with a treatment)
  contracts/ui/blocks.json             (block catalogue)

Names are canonicalised through ALIASES so one meaning has one name.
``--check`` verifies the outputs are current and the invariants hold.

    uv run python tools/freeze_coverage.py [--check]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
PARTS = REPO / "reports" / "consolidation" / "p01" / "freeze"
UI = REPO / "contracts" / "ui"
COVERAGE = UI / "showcase-coverage.json"
EXPORTS_RAW = UI / "upstream-exports.raw.json"
EXPORTS = UI / "upstream-exports.json"
BLOCKS = UI / "blocks.json"
SEED = UI / "component-seed.json"

CLASSES = {
    "python-component",
    "compound-block",
    "frontend-behaviour",
    "theme",
    "form-pattern",
    "native-example",
    "integration-pattern",
    "reference-application",
    "excluded",
}
# Dispositions set by tools/close_coverage.py once a row is proven; kept here.
CLOSED = {"implemented", "internal"}
ADAPTERS = {
    "mantine",
    "input",
    "overlay",
    "form",
    "datatable",
    "chart",
    "dates",
    "editor",
    "custom",
    "html",
    "none",
}

# One meaning, one name. Seed names win over Mantine export names; window-scoped
# imperative APIs live on Window; app-level desktop helpers follow P02.06.
ALIASES: dict[str, str] = {
    "ui.GridCol": "ui.GridColumn",
    "ui.Splitter": "ui.SplitPane",
    "prop:Splitter.sizes": "prop:SplitPane.sizes",
    "event:Splitter.sizes_change": "event:SplitPane.sizes_change",
    "ui.Schedule": "ui.Scheduler",
    "prop:Schedule.events": "prop:Scheduler.events",
    "ui.Diff": "ui.DiffViewer",
    "ui.CommandPalette": "ui.Spotlight",
    "prop:ValueComponent.debounce_ms": "prop:TextInput.debounce",
    "prop:TextInput.change_policy": "prop:ValueComponent.sync",
    "prop:Box.class_name": "prop:Component.classes",
    "prop:Box.class_names": "prop:Component.classes",
    "prop:Box.style": "prop:Component.styles",
    "prop:Box.styles": "prop:Component.styles",
    # no common `disabled` prop: the roles pattern disables actions
    "Component.enabled": "prop:Button.disabled",
    "Component.visible": "prop:Component.visible",
    "Component.scroll_into_view": "ui.Component.scroll_into_view",
    "prop:ColorInput.eye_dropper": "prop:ColorInput.with_eye_dropper",
    "Window.copy_text": "app.set_clipboard_text",
    "app.clipboard": "app.set_clipboard_text",
    "Window.pick_files": "app.open_file",
    "app.file_dialog": "app.open_file",
    "app.load_stylesheet": "app.add_css_file",
    "Application.on_error": "app.on_error",
    "Application.set_theme": "app.set_theme",
    "Application.window": "app.window",
    "app.color_scheme": "Window.environment",
    "app.network": "Window.environment",
    "app.locale": "Window.environment",
    "Window.visibility": "Window.environment",
    "app.idle": "Window.set_idle_timeout",
    "app.route": "Window.navigate",
    "Window.fullscreen": "Window.set_fullscreen",
    "Window.title": "Window.set_title",
    "Window.hotkeys": "ui.Hotkeys",
    "ui.Modal.open": "Window.open_modal",
    "ui.Modal.update": "Window.update_modal",
    "ui.Modal.close": "Window.close_modal",
    "ui.Modal.close_all": "Window.close_all_modals",
    "ui.Notification.show": "Window.notify",
    "ui.Notification.update": "Window.update_notification",
    "ui.Notification.hide": "Window.hide_notification",
    "ui.Notification.clear": "Window.clean_notifications",
    "ui.validators.is_j_s_o_n_string": "ui.validators.is_json_string",
    "ui.validators.is_not_empty_h_t_m_l": "ui.validators.is_not_empty_html",
    # P03.07 canonicalisation (same meaning, real API names): native namespaces
    # live on ``app.native``; debounce is a text-input keyword; throttling is
    # State/decorator level; responsive props are common to every component.
    "app.os.get_locale_info": "app.native.os.get_locale_info",
    "app.net.get": "app.native.net.get",
    "app.computer.get_os_info": "app.native.computer.get_os_info",
    "prop:ValueComponent.debounce": "prop:TextInput.debounce",
    "prop:ValueComponent.throttle_ms": "ui.State.throttled",
    "prop:Box.visible_from": "prop:Component.visible_from",
    "prop:Box.hidden_from": "prop:Component.hidden_from",
    # dashboard compositions are catalogue blocks (contracts/ui/blocks.json)
    "ui.DashboardGrid": "ui.blocks.DashboardGrid",
    "ui.StatsCard": "ui.blocks.StatsCard",
    "ui.SettingsPanel": "ui.blocks.SettingsPanel",
}
_NP = re.compile(r"^ui\.NavigationProgress\.\w+$")

# Seed names with no showcase row; each is still mandatory in its phase.
SEED_ONLY = {
    "SearchInput": "P03",
    "CodeEditor": "P04",
    "MarkdownEditor": "P04",
    "FieldList": "P04",
    "FilterPanel": "P04",
    "EmptyState": "P04",
    "Html": "P05",
    "HtmlFile": "P05",
    "CustomComponent": "P05",
    "Terminal": "F02A",
    "StreamingText": "F02C",
    "StreamingMarkdown": "F02C",
    "LogViewer": "F02C",
}

TARGET_RE = re.compile(
    r"^(ui(\.blocks|\.validators)?\.[A-Za-z_][\w.]*|Window\.\w+|app\.[\w.]+|"
    r"(prop|event):[\w.]+|examples/[\w./-]+|renderer-internal|asyncio|neutralino\.\w+|"
    r"RpcContext\.\w+)$"
)


def canon(name: str) -> str:
    if _NP.match(name):
        return "Window.navigation_progress"
    return ALIASES.get(name, name)


def _uniq(xs: list[str]) -> list[str]:
    out: list[str] = []
    for x in xs:
        if x not in out:
            out.append(x)
    return out


def load(p: Path) -> Any:
    return json.loads(p.read_text(encoding="utf-8"))


def build() -> tuple[dict[str, Any], list[dict[str, Any]], Any, list[str]]:
    errors: list[str] = []
    cov = load(COVERAGE)
    parts: dict[str, dict[str, Any]] = {}
    for f in ("core-extensions.json", "hooks-native-patterns.json", "ui-blocks.json"):
        for k, v in load(PARTS / f).items():
            if k in parts:
                errors.append(f"row {k} in two parts")
            parts[k] = v
    ids = [e["id"] for e in cov["entries"]]
    if sorted(ids) != sorted(parts):
        errors.append(
            f"row id mismatch: missing {sorted(set(ids) - set(parts))[:5]}, "
            f"extra {sorted(set(parts) - set(ids))[:5]}"
        )
    for e in cov["entries"]:
        r = parts.get(e["id"])
        if r is None:
            continue
        cls = r["classification"]
        if cls not in CLASSES:
            errors.append(f"{e['id']}: bad classification {cls}")
        if r.get("adapter", "none") not in ADAPTERS:
            errors.append(f"{e['id']}: bad adapter {r.get('adapter')}")
        targets = _uniq([canon(t) for t in r.get("targets", [])])
        for t in targets:
            if not TARGET_RE.match(t):
                errors.append(f"{e['id']}: bad target name {t!r}")
        if cls == "excluded":
            if not r.get("exclusion_reason"):
                errors.append(f"{e['id']}: excluded without reason")
        elif not targets:
            errors.append(f"{e['id']}: no target")
        e["classification"] = cls
        e["targets"] = targets
        e["implementation_phase"] = r["implementation_phase"]
        e["adapter"] = r.get("adapter", "none")
        e["seed"] = sorted(set(r.get("seed", [])))
        e["freeze_notes"] = r.get("freeze_notes", "")
        e["exclusion_reason"] = r.get("exclusion_reason")
        if cls == "excluded":
            e["disposition"] = "excluded"
        elif e.get("disposition") not in CLOSED:
            e["disposition"] = "frozen"
    cov["frozen"] = {
        "task": "P01.02",
        "rules": "reports/consolidation/p01/coverage-freeze-rules.md",
        "pinned": "@mantine/* 9.8.3",
        "seed_only": SEED_ONLY,
        "note": "disposition 'frozen' = scope and names decided, not implemented; "
        "P03-P06 close each row with public_api, example, tests and evidence.",
    }

    raw = load(EXPORTS_RAW)
    want = {(p, x["name"]) for p, xs in raw["packages"].items() for x in xs}
    exports: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for x in load(PARTS / "upstream-exports.json"):
        key = (x["package"], x["name"])
        if key in seen:
            errors.append(f"export twice: {key}")
        seen.add(key)
        kind, _, tgt = x["treatment"].partition(":")
        if kind not in (
            "component",
            "subcomponent",
            "behaviour",
            "provider-or-internal",
            "excluded",
        ):
            errors.append(f"export {key}: bad treatment {x['treatment']}")
        if kind in ("component", "subcomponent", "behaviour"):
            x["treatment"] = f"{kind}:{canon(tgt)}"
        exports.append(x)
    if seen != want:
        errors.append(
            f"export inventory mismatch: missing {sorted(want - seen)[:5]}, extra {sorted(seen - want)[:5]}"
        )
    exports.sort(key=lambda x: (x["package"], x["name"]))

    # Seed coverage: every seed name is a row seed, a ui target, or seed-only.
    seed = load(SEED)
    covered: set[str] = set()
    for e in cov["entries"]:
        covered.update(e["seed"])
        for t in e["targets"]:
            m = re.match(r"^ui\.(?:blocks\.)?([A-Z]\w*)", t)
            if m:
                covered.add(m.group(1))
    for x in exports:
        m = re.match(r"^component:ui\.([A-Z]\w*)$", x["treatment"])
        if m:
            covered.add(m.group(1))
    for group, names in seed["groups"].items():
        for n in names:
            if n not in covered and n not in SEED_ONLY and n != "CommandPalette":
                errors.append(f"seed {group}.{n} not covered")
    blocks = load(PARTS / "blocks-catalogue.json")
    return cov, exports, blocks, errors


def dump(obj: Any) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    cov, exports, blocks, errors = build()
    outs = {
        COVERAGE: dump(cov),
        EXPORTS: dump({"schema_version": 1, "pinned": "9.8.3", "exports": exports}),
        BLOCKS: dump({"schema_version": 1, "blocks": blocks}),
    }
    if a.check:
        errors += [
            f"{p.relative_to(REPO)} is stale"
            for p, s in outs.items()
            if not p.is_file() or p.read_text(encoding="utf-8") != s
        ]
    for e in errors:
        print(e, file=sys.stderr)
    if errors:
        return 1
    if not a.check:
        for p, s in outs.items():
            p.write_text(s, encoding="utf-8", newline="\n")
    c = Counter(e["classification"] for e in cov["entries"])
    t = Counter(x["treatment"].split(":")[0] for x in exports)
    print(f"coverage frozen: {len(cov['entries'])} rows {dict(sorted(c.items()))}")
    print(f"upstream exports: {len(exports)} {dict(sorted(t.items()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
