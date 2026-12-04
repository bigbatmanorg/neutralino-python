"""Theme tokens as Python data: global, per window, and a palette from one colour.

Run: uv run python examples/patterns/theme_from_backend.py

``ui.theme(...)`` builds a validated mapping of design tokens (colour scheme,
primary colour, radius, fonts, custom palettes). ``app.set_theme`` applies it to
every window that has no override of its own; ``Window.set_theme`` changes one
window only. ``palette_from`` turns a single ``#rrggbb`` colour into the ten
shades a Mantine palette needs. Invalid tokens (an unknown key, a colour that
is not a colour) raise ``ValidationError`` before anything reaches the page, so
the theme in force never changes by accident.
"""

from __future__ import annotations

import re
from typing import Any

from neutralino import ValidationError, ui

HEX = re.compile(r"#[0-9a-fA-F]{6}")
SCHEMES = ("light", "dark")


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> str:
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b, strict=True))


def palette_from(color: str) -> list[str]:
    """Ten shades, lightest first, with ``color`` itself at index 6 (Mantine's default shade)."""
    if not HEX.fullmatch(color):
        raise ValidationError("a palette is generated from a #rrggbb colour")
    base = (int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16))
    white, black = (255, 255, 255), (0, 0, 0)
    light = [_mix(base, white, t) for t in (0.92, 0.82, 0.68, 0.52, 0.34, 0.16)]
    dark = [_mix(base, black, t) for t in (0.14, 0.28, 0.42)]
    return [*light, color.lower(), *dark]


def brand_theme(color: str, scheme: str = "light") -> dict[str, Any]:
    return ui.theme(
        color_scheme=scheme,  # type: ignore[arg-type]
        primary_color="brand",
        colors={"brand": palette_from(color)},
        radius="md",
    )


def build(app: ui.Application | ui.AsyncApplication) -> dict[str, Any]:
    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Theme from Python", order=3)
        colour = ui.TextInput(label="Brand colour", value="#e8590c", placeholder="#rrggbb")
        scope = ui.SegmentedControl(data=["all windows", "this window"], value="all windows")
        scheme = ui.SegmentedControl(data=list(SCHEMES), value="light")
        status = ui.Text("default theme", dimmed=True)
        button = ui.Button("Apply", on_click=lambda ev: apply())
        with ui.Group():
            ui.Button("Primary button")
            ui.Badge("badge")

        def apply() -> None:
            try:
                theme = brand_theme(str(colour.value or ""), str(scheme.value or "light"))
                window = ui.current_window()
                if scope.value == "this window" and window is not None:
                    window.set_theme(**theme)
                else:
                    app.set_theme(theme)
            except ValidationError as err:
                status.update(text=f"rejected {colour.value!r}: {err}")
                return
            status.update(text=f"applied {colour.value} to {scope.value}")

    return {
        "colour": colour, "scope": scope, "scheme": scheme, "status": status, "apply": button,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(title="Theme from Python", width=460, height=360)
    build(app)
    app.run()


if __name__ == "__main__":
    main()
