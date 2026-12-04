"""Settings screen: validated profile form, live theme switch, persisted atomically to settings.json."""

from __future__ import annotations

from neutralino import ui
from neutralino.ui import validators as v

APP_ID = "cleanroom.settings"
DEFAULTS = {"display_name": "Anonymous", "email": "", "page_size": 25, "notifications": True, "theme": "light"}

app = ui.Application(title="Settings", width=640, height=620, profile="restricted", app_id=APP_ID)


SETTINGS_PATH = app.paths.config_dir / "settings.json"  # documented location of app.settings


READY = app.paths.state_dir / "page-ready"  # touched when the page has loaded


def current() -> dict:
    """Stored values merged over the defaults, each one re-validated (a hand-edited file may lie)."""
    raw = app.settings.as_dict()
    out = dict(DEFAULTS)
    if isinstance(raw.get("display_name"), str) and 2 <= len(raw["display_name"]) <= 40:
        out["display_name"] = raw["display_name"]
    if isinstance(raw.get("email"), str):
        out["email"] = raw["email"]
    if isinstance(raw.get("page_size"), int) and not isinstance(raw["page_size"], bool) and 5 <= raw["page_size"] <= 200:
        out["page_size"] = raw["page_size"]
    if isinstance(raw.get("notifications"), bool):
        out["notifications"] = raw["notifications"]
    if raw.get("theme") in ("light", "dark"):
        out["theme"] = raw["theme"]
    return out


def apply_theme(name: str) -> None:
    app.set_theme(ui.theme(color_scheme=name, primary_color="teal"))


apply_theme(current()["theme"])


@app.page("/")
def home() -> None:
    cfg = current()
    # the page reports its environment once loaded: a page-originated "ready" signal (used by the tests)
    ui.current_window().on_environment_change(lambda ev: READY.write_text("ready\n"))

    def theme_changed(ev: ui.ChangeEvent) -> None:
        name = "dark" if ev.value else "light"
        apply_theme(name)
        app.settings.set("theme", name)
        status.update(text=f"Theme: {name} (saved)", c="dimmed")

    def saved(ev: ui.SubmitEvent) -> None:  # runs only after the validators passed
        vals = ev.values
        email = str(vals["email"]).strip()
        page_size = int(vals["page_size"])
        if not 5 <= page_size <= 200:  # Python is authoritative
            form.set_errors({"page_size": "Between 5 and 200"})
            return
        app.settings.update(
            display_name=str(vals["display_name"]).strip(),
            email=email,
            page_size=page_size,
            notifications=bool(vals["notifications"]),
        )
        status.update(text=f"Saved to {SETTINGS_PATH}", c="green")

    def reset() -> None:
        form.reset()
        status.update(text="Form reset to the saved values", c="dimmed")

    with ui.Stack(gap="md", p="lg"):
        ui.Title("Settings", order=3)
        ui.Switch(label="Dark theme", checked=cfg["theme"] == "dark", on_change=theme_changed)
        with ui.Form(on_submit=saved) as form:
            with ui.Stack(gap="sm"):
                ui.TextInput(
                    name="display_name", label="Display name", value=cfg["display_name"],
                    validator=v.all_of(v.required(), v.length(min=2, max=40)),
                )
                ui.TextInput(name="email", label="E-mail", value=cfg["email"], validator=v.email())
                ui.NumberInput(
                    name="page_size", label="Rows per page", value=cfg["page_size"],
                    min=5, max=200, allow_decimal=False, validator=v.integer(),
                )
                ui.Switch(name="notifications", label="Show notifications", checked=cfg["notifications"])
                with ui.Group(gap="sm"):
                    ui.Button("Save", type="submit")
                    ui.Button("Reset", variant="default", on_click=reset)
        status = ui.Text("Ready", size="sm")



if __name__ == "__main__":
    app.run()
