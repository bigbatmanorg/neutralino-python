# ruff: noqa: E501 (long lines are code text written verbatim into the app)
"""F10 user change for a hybrid app: the plain-JS counter gets a ``step``
prop; Python adds a Reset button (a component command) and a milestone text."""

from pathlib import Path

p = Path("hybrid_app/components/counter.mjs")
s = p.read_text(encoding="utf-8")
s = s.replace("  let count = 0;\n", "  let count = 0;\n  let step = 1;\n", 1)
s = s.replace(
    "      label.textContent = props.label ?? 'Count';\n      button =",
    "      label.textContent = props.label ?? 'Count';\n      step = Number(props.step ?? 1);\n      button =",
    1,
)
old = "        count += 1;"
assert old in s
s = s.replace(old, "        count += step;")
old = "    update(props) {\n      label.textContent = props.label ?? 'Count';"
assert old in s
s = s.replace(old, old + "\n      step = Number(props.step ?? 1);")
p.write_text(s, encoding="utf-8")

p = Path("hybrid_app/app.py")
s = p.read_text(encoding="utf-8")
old = """@app.page("/")"""
s = s.replace(
    old,
    '''def milestone(count: int) -> str:
    """User change (F10): a message for every tenth click."""
    return f"Milestone: {count}!" if count and count % 10 == 0 else ""


@app.page("/")''',
)
old = """            status.text = f"Counter clicked {data.get('count', 0)} time(s)."

        ui.CustomComponent("plain-counter", props={"label": "Clicks"}, on_event=clicked)"""
assert old in s
s = s.replace(
    old,
    """            count = data.get("count", 0)
            status.text = f"Counter at {count}. {milestone(count)}".strip()

        counter = ui.CustomComponent(
            "plain-counter", props={"label": "Clicks", "step": 5}, on_event=clicked
        )

        def reset() -> None:
            counter.send("reset", 0)
            status.text = "Counter reset."

        ui.Button("Reset", variant="light", on_click=reset)""",
)
p.write_text(s, encoding="utf-8")
Path("tests/test_user_change.py").write_text(
    '''"""Tests of the F10 user change."""

from hybrid_app.app import milestone


def test_milestone() -> None:
    assert milestone(0) == "" and milestone(5) == ""
    assert milestone(10) == "Milestone: 10!"
''',
    encoding="utf-8",
)
