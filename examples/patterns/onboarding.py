"""First-run onboarding: steps and answers owned by Python, persisted across restarts.

Run: uv run python examples/patterns/onboarding.py

The whole flow is one JSON value (``{"step", "name", "theme", "done"}``) held in a
``ui.State`` that is saved to the application's settings file with
``State.persist``. Closing the window half way and starting again resumes at the
same step with the same answers; once the last step is confirmed the stepper is
never shown again and the application starts on its main page. ``decode``
validates what was stored, so a damaged or hand-edited file falls back to the
beginning instead of breaking the page.
"""

from __future__ import annotations

from typing import Any, cast

from neutralino import ui

KEY = "onboarding"
STEPS = ("Welcome", "About you", "Preferences")
THEMES = ("light", "dark")
DEFAULT: dict[str, Any] = {"step": 0, "name": "", "theme": "light", "done": False}


def decode(raw: Any) -> dict[str, Any]:
    """Validate a stored value (raise to ignore it)."""
    if not isinstance(raw, dict):
        raise ValueError("onboarding must be an object")
    stored = cast("dict[str, Any]", raw)
    step, name, theme, done = (stored.get(k) for k in ("step", "name", "theme", "done"))
    if (
        not isinstance(step, int)
        or isinstance(step, bool)
        or not 0 <= step < len(STEPS)
        or not isinstance(name, str)
        or len(name) > 80
        or theme not in THEMES
        or not isinstance(done, bool)
    ):
        raise ValueError("invalid onboarding state")
    return {"step": step, "name": name, "theme": theme, "done": done}


def build(app: ui.Application | ui.AsyncApplication) -> dict[str, Any]:
    flow: ui.State[dict[str, Any]] = ui.State(dict(DEFAULT))
    flow.persist(app.settings, KEY, decode=decode)

    def change(**fields: Any) -> None:
        flow.set({**flow.value, **fields})

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Welcome to the app", order=3)
        # The main view, shown once onboarding is done.
        main_view = ui.Paper(with_border=True, p="md")
        with main_view:
            hello = ui.Text()
            restart = ui.Button("Run onboarding again", variant="subtle")
        # The onboarding view.
        wizard = ui.Stack(gap="sm")
        with wizard:
            stepper = ui.Stepper(active=flow.value["step"], allow_next_steps_select=False)
            with stepper:
                with ui.StepperStep(label=STEPS[0], description="Say hello"):
                    ui.Text("This takes three short steps.")
                with ui.StepperStep(label=STEPS[1], description="Your name"):
                    name = ui.TextInput(label="What should we call you?", value=flow.value["name"])
                with ui.StepperStep(label=STEPS[2], description="Look and feel"):
                    theme = ui.SegmentedControl(data=list(THEMES), value=flow.value["theme"])
            with ui.Group():
                back = ui.Button("Back", variant="default")
                forward = ui.Button("Next")

        def named(ev: ui.ChangeEvent[str]) -> None:
            change(name=str(ev.value or ""))

        def themed(ev: ui.ChangeEvent[str]) -> None:
            change(theme=str(ev.value))

        def previous(ev: ui.Event) -> None:
            change(step=max(0, flow.value["step"] - 1))

        def again(ev: ui.Event) -> None:
            flow.set({**DEFAULT})

        name.on("change", named)
        theme.on("change", themed)
        back.on("click", previous)

        def advance(ev: ui.Event) -> None:
            if flow.value["step"] < len(STEPS) - 1:
                change(step=flow.value["step"] + 1)
            else:
                change(done=True)

        forward.on("click", advance)
        restart.on("click", again)

        def render(state: dict[str, Any]) -> None:
            done = state["done"]
            main_view.update(visible=done)
            wizard.update(visible=not done)
            stepper.update(active=state["step"])
            back.update(disabled=state["step"] == 0)
            forward.update(label="Finish" if state["step"] == len(STEPS) - 1 else "Next")
            hello.update(text=f"Hello, {state['name'] or 'friend'} ({state['theme']} theme)")

        flow.subscribe(render, immediate=True)
    return {
        "flow": flow, "stepper": stepper, "name": name, "theme": theme, "back": back,
        "forward": forward, "main_view": main_view, "wizard": wizard, "hello": hello,
        "restart": restart,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(title="Onboarding", width=520, height=420, app_id="neutralino_onboarding")
    build(app)
    app.run()


if __name__ == "__main__":
    main()
