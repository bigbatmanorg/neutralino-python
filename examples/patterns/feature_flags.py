"""Feature flags decided in Python: a stable percentage rollout gates components.

Run: uv run python examples/patterns/feature_flags.py

Python owns the flags (``{"enabled": bool, "rollout": 0..100}`` per name). A user
is in a flag's rollout when a stable hash of ``flag:user`` falls under the
percentage, so the same user always gets the same answer and raising the
percentage only adds users, never flips others off. The page never sees the
rules: components bind to the result with ``State.bind`` and appear or
disappear through ``visible`` (a hidden component is not sent to the page at
all). Changing a flag, its rollout or the signed-in user updates the page live.
"""

from __future__ import annotations

import hashlib
from typing import Any

from neutralino import ui

USERS = ("alice", "bob", "carol", "dave", "erin")
FLAG = "new-export"
DEFAULT_FLAGS: dict[str, dict[str, Any]] = {FLAG: {"enabled": True, "rollout": 50}}
ROLLOUTS = ("0", "25", "50", "100")


def bucket(user: str, flag: str) -> int:
    """A stable bucket 0..99 for ``user`` and ``flag`` (SHA-256, not ``hash()``)."""
    digest = hashlib.sha256(f"{flag}:{user}".encode()).digest()
    return int.from_bytes(digest[:8], "big") % 100


def is_on(flags: dict[str, dict[str, Any]], flag: str, user: str) -> bool:
    spec = flags.get(flag)
    return bool(spec and spec["enabled"] and bucket(user, flag) < int(spec["rollout"]))


def build(app: ui.Application | ui.AsyncApplication) -> dict[str, Any]:
    flags: ui.State[dict[str, dict[str, Any]]] = ui.State(
        {k: dict(v) for k, v in DEFAULT_FLAGS.items()}
    )
    user: ui.State[str] = ui.State(USERS[0])

    def set_flag(name: str, **changes: Any) -> None:
        """The one place that changes a flag (a console, a file or a service would call it)."""
        current = flags.value
        flags.set({**current, name: {**current[name], **changes}})

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Feature flags", order=3)
        who = ui.Select(
            label="Signed in as",
            data=list(USERS),
            value=user.value,
            allow_deselect=False,
            on_change=lambda ev: user.set(str(ev.value)),
        )
        rollout = ui.SegmentedControl(
            data=list(ROLLOUTS),
            value=str(flags.value[FLAG]["rollout"]),
            on_change=lambda ev: set_flag(FLAG, rollout=int(ev.value or 0)),
        )
        kill = ui.Switch(
            label="Flag enabled",
            checked=True,
            on_change=lambda ev: set_flag(FLAG, enabled=bool(ev.value)),
        )
        # The gated component: present only while the flag is on for this user.
        panel = ui.Paper(with_border=True, p="sm")
        with panel:
            ui.Text("New export is available for you", fw=600)
            ui.Button("Export (new)")
        everyone = ui.Text()

        def refresh(_: object = None) -> None:
            on = is_on(flags.value, FLAG, user.value)
            panel.update(visible=on)
            everyone.update(
                text="Rollout: "
                + ", ".join(f"{u} {'on' if is_on(flags.value, FLAG, u) else 'off'}" for u in USERS)
            )

        flags.subscribe(refresh)
        user.subscribe(refresh)
        refresh()
    return {
        "flags": flags, "user": user, "set_flag": set_flag, "panel": panel, "who": who,
        "rollout": rollout, "kill": kill, "everyone": everyone,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(title="Feature flags", width=520, height=420)
    build(app)
    app.run()


if __name__ == "__main__":
    main()
