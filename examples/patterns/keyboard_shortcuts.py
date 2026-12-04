"""Keyboard shortcuts owned by Python: actions, bindings, conflicts and a palette.

Run: uv run python examples/patterns/keyboard_shortcuts.py

``Shortcuts`` is the single table of actions and their key bindings. ``ui.Hotkeys``
listens in the page and reports the (normalised) binding that was pressed;
Python looks up the action and runs it. The same table feeds a ``ui.Spotlight``
palette (Ctrl+K) that lists every action with its shortcut, and ``ui.Kbd`` shows
the binding the way the platform writes it (``mod`` is Ctrl, or Cmd on macOS).

Rebinding is checked in Python before anything changes: the combination must be
valid (``ui.normalize_binding``), must not be reserved for the palette, and must
not already belong to another action; a refused rebind leaves every binding as it
was.
"""

from __future__ import annotations

import sys
from typing import Any

from neutralino import ValidationError, ui

PALETTE = "mod+k"  # reserved: opens the Spotlight
ACTIONS: dict[str, tuple[str, str]] = {  # id -> (label, default binding)
    "save": ("Save", "mod+s"),
    "find": ("Find", "mod+f"),
    "new": ("New document", "mod+shift+n"),
}
SYMBOLS = {
    "mod": ("Ctrl", "⌘"),
    "ctrl": ("Ctrl", "⌃"),
    "alt": ("Alt", "⌥"),
    "shift": ("Shift", "⇧"),
}


MAC = sys.platform == "darwin"


def effective(binding: str) -> str:
    """The physical key combination: ``mod`` is Cmd on macOS and Ctrl elsewhere, so ``ctrl+k``
    and ``mod+k`` are the same keys on Linux and Windows."""
    plain = "meta" if MAC else "ctrl"
    return "+".join("mod" if part == plain else part for part in binding.split("+"))


def display(binding: str, *, mac: bool = False) -> str:
    """How a binding is written on this platform (``mod+s`` -> ``Ctrl+S`` / ``⌘S``)."""
    *mods, key = binding.split("+")
    parts = [SYMBOLS.get(m, (m.title(), m.title()))[1 if mac else 0] for m in mods]
    parts.append(key.upper() if len(key) == 1 else key.title())
    return "".join(parts) if mac else "+".join(parts)


class Shortcuts:
    """Actions and their bindings, with the rules for changing them."""

    def __init__(self) -> None:
        self.labels = {i: label for i, (label, _) in ACTIONS.items()}
        self.bindings = {i: ui.normalize_binding(b) for i, (_, b) in ACTIONS.items()}

    def action_for(self, binding: str) -> str | None:
        return next(
            (i for i, b in self.bindings.items() if effective(b) == effective(binding)), None
        )

    def rebind(self, action: str, combo: str) -> str:
        """Give ``action`` a new binding or raise ``ValidationError``; returns the normal form."""
        if action not in self.bindings:
            raise ValidationError(f"unknown action {action!r}")
        binding = ui.normalize_binding(combo)
        if effective(binding) == PALETTE:
            raise ValidationError(f"{display(binding)} is reserved for the command palette")
        owner = self.action_for(binding)
        if owner is not None and owner != action:
            raise ValidationError(f"{display(binding)} is already used by {self.labels[owner]}")
        self.bindings[action] = binding
        return binding


def build(app: ui.Application | ui.AsyncApplication) -> dict[str, Any]:
    keys = Shortcuts()
    performed: list[str] = []

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Keyboard shortcuts", order=3)
        hotkeys = ui.Hotkeys(list(keys.bindings.values()))
        palette = ui.Spotlight(shortcut=[PALETTE], actions=[], search_placeholder="Run an action")
        last = ui.Text("press a shortcut, or Ctrl+K", dimmed=True)
        status = ui.Text("")
        kbds: dict[str, ui.Kbd] = {}
        fields: dict[str, ui.TextInput] = {}
        rebind_buttons: dict[str, ui.Button] = {}

        def run(action: str) -> None:
            performed.append(action)
            last.update(text=f"ran {keys.labels[action]}")

        def refresh() -> None:
            hotkeys.update(bindings=list(keys.bindings.values()))
            palette.update(
                actions=[
                    {"id": i, "label": keys.labels[i], "description": display(keys.bindings[i])}
                    for i in keys.labels
                ]
            )
            for i, kbd in kbds.items():
                kbd.update(text=display(keys.bindings[i]))

        def do_rebind(action: str) -> None:
            try:
                binding = keys.rebind(action, str(fields[action].value or ""))
            except ValidationError as err:
                status.update(text=f"refused: {err}")
                return
            refresh()
            status.update(text=f"{keys.labels[action]} is now {display(binding)}")

        def pressed(ev: ui.Event) -> None:
            action = keys.action_for(str(ev.payload["value"]))
            if action is not None:
                run(action)

        def picked(ev: ui.SpotlightActionEvent) -> None:
            run(ev.action)

        hotkeys.on("hotkey", pressed)
        palette.on("action", picked)
        for i in keys.labels:
            with ui.Group(gap="sm", align="flex-end"):
                ui.Text(keys.labels[i])
                kbds[i] = ui.Kbd(display(keys.bindings[i]))
                fields[i] = ui.TextInput(placeholder="new shortcut, e.g. mod+j", size="xs")
                rebind_buttons[i] = ui.Button(
                    "Rebind", size="xs", variant="light", on_click=lambda ev, i=i: do_rebind(i)
                )
        refresh()
    return {
        "keys": keys, "performed": performed, "hotkeys": hotkeys, "palette": palette,
        "last": last, "status": status, "kbds": kbds, "fields": fields,
        "rebind": rebind_buttons,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(title="Keyboard shortcuts", width=560, height=380)
    build(app)
    app.run()


if __name__ == "__main__":
    main()
