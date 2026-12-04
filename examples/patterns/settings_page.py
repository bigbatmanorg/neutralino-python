"""A settings page generated from a schema: validated in Python, saved atomically, applied live.

Run: uv run python examples/patterns/settings_page.py

``SCHEMA`` is plain data. Switches and selects become a ``ui.blocks.SettingsPanel``
that applies every change at once; text and number fields become a ``ui.Form``
whose fields carry validators built from the same schema (``ui.validators``), so
an invalid value is refused with its message before anything is saved. The values
live in one ``ui.State`` that ``State.persist`` writes to the application's
settings file (an atomic JSON replace) on every change, and the "preview" line
follows the state, which is what "applied live" means for a real application.
"Reset to defaults" puts the schema defaults back in the state, the panel and the
form. ``validate`` is the authoritative check (used again on submit); a stored
value that does not validate is ignored on load.
"""

from __future__ import annotations

from typing import Any, cast

from neutralino import ui

KEY = "preferences"
SCHEMA: list[dict[str, Any]] = [
    {"key": "autosave", "kind": "switch", "label": "Autosave", "default": True},
    {"key": "notify", "kind": "switch", "label": "Notifications", "default": False},
    {"key": "language", "kind": "select", "label": "Language", "options": ["en", "de"],
     "default": "en"},
    {"key": "display_name", "kind": "text", "label": "Display name", "default": "",
     "min": 2, "max": 30},
    {"key": "interval", "kind": "number", "label": "Autosave every (minutes)", "default": 5,
     "min": 1, "max": 60},
]  # fmt: skip
BY_KEY = {f["key"]: f for f in SCHEMA}


def defaults() -> dict[str, Any]:
    return {f["key"]: f["default"] for f in SCHEMA}


def rule(spec: dict[str, Any]) -> Any:
    """The ``ui.validators`` rule of one field (``None`` for switches and selects)."""
    v = ui.validators
    if spec["kind"] == "text":
        return v.all_of(v.required(), v.length(min=spec["min"], max=spec["max"]))
    if spec["kind"] == "number":
        return v.all_of(v.required(), v.integer(), v.range(min=spec["min"], max=spec["max"]))
    return None


def validate(values: dict[str, Any]) -> dict[str, str]:
    """Errors by key (empty when everything is valid): the authoritative check."""
    errors: dict[str, str] = {}
    for spec in SCHEMA:
        key, value = spec["key"], values.get(spec["key"])
        if spec["kind"] == "switch":
            ok = isinstance(value, bool)
        elif spec["kind"] == "select":
            ok = value in spec["options"]
        else:
            err = rule(spec)(value)
            ok = err is None and (spec["kind"] != "number" or not isinstance(value, bool))
            if err is not None:
                errors[key] = str(err)
        if not ok and key not in errors:
            errors[key] = "Invalid value"
    return errors


def decode(raw: Any) -> dict[str, Any]:
    """A stored value, or ``ValueError`` (the stored value is then ignored)."""
    if not isinstance(raw, dict):
        raise ValueError("preferences must be an object")
    stored = cast("dict[str, Any]", raw)
    values = {**defaults(), **{k: v for k, v in stored.items() if k in BY_KEY}}
    if validate(values):
        raise ValueError("stored preferences are invalid")
    return values


def build(app: ui.Application | ui.AsyncApplication) -> dict[str, Any]:
    prefs: ui.State[dict[str, Any]] = ui.State(defaults())
    prefs.persist(app.settings, KEY, decode=decode)
    inputs: dict[str, Any] = {}

    def merge(**changes: Any) -> None:
        prefs.set({**prefs.value, **changes})

    with app.page("/"), ui.Stack(gap="md"):
        ui.Title("Settings", order=3)
        panel = ui.blocks.SettingsPanel(
            [
                ui.blocks.SettingSpec(
                    key=f["key"], label=f["label"], kind=f["kind"],
                    options=f.get("options", ()), default=prefs.value[f["key"]],
                )
                for f in SCHEMA
                if f["kind"] in ("switch", "select")
            ],
            title="Behaviour",
            on_change=lambda ev: merge(**ev.values),
        )  # fmt: skip
        with ui.Form(on_submit=lambda ev: save(getattr(ev, "values", None))) as form:
            with ui.Stack(gap="xs"):
                for f in SCHEMA:
                    if f["kind"] == "text":
                        inputs[f["key"]] = ui.TextInput(
                            name=f["key"], label=f["label"], value=prefs.value[f["key"]],
                            validator=rule(f),
                        )  # fmt: skip
                    elif f["kind"] == "number":
                        inputs[f["key"]] = ui.NumberInput(
                            name=f["key"], label=f["label"], value=prefs.value[f["key"]],
                            validator=rule(f),
                        )  # fmt: skip
                with ui.Group():
                    save_button = ui.Button("Save", type="submit")
                    reset_button = ui.Button("Reset to defaults", variant="default")
        preview = ui.Text()

        def save(values: dict[str, Any] | None) -> None:
            if not isinstance(values, dict):  # not a real form submission
                status.update(text="not saved: no form values")
                return
            errors = validate({**prefs.value, **values})  # the page's checks are not trusted
            if errors:
                status.update(
                    text="not saved: " + "; ".join(f"{k}: {m}" for k, m in errors.items())
                )
                return
            merge(**{k: values[k] for k in inputs})
            status.update(text="saved")

        def reset(ev: ui.Event) -> None:
            prefs.set(defaults())
            panel.set_values({k: v for k, v in defaults().items() if k not in inputs}, notify=False)
            for key, comp in inputs.items():
                comp.update(value=defaults()[key])
            status.update(text="defaults restored")

        status = ui.Text("", size="xs", dimmed=True)
        reset_button.on("click", reset)
        prefs.bind(
            preview,
            "text",
            lambda p: (
                f"Hello {p['display_name'] or 'stranger'}: {p['language']}, "
                f"autosave {'every ' + str(p['interval']) + ' min' if p['autosave'] else 'off'}, "
                f"notifications {'on' if p['notify'] else 'off'}"
            ),
        )
    return {
        "prefs": prefs, "save_values": save, "panel": panel, "form": form, "inputs": inputs,
        "save": save_button, "reset": reset_button, "preview": preview, "status": status,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(title="Settings", width=520, height=640, app_id="neutralino_settings_page")
    build(app)
    app.run()


if __name__ == "__main__":
    main()
