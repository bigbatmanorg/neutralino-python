"""F10 user change for a react app (Python side only; the compiled widget is
used as shipped): another label and start value, and a parity text."""

from pathlib import Path

p = Path("react_app/app.py")
s = p.read_text(encoding="utf-8")
old = """@app.page("/")"""
s = s.replace(
    old,
    '''def describe(value: int) -> str:
    """User change (F10)."""
    return f"React widget value: {value} ({'even' if value % 2 == 0 else 'odd'})"


@app.page("/")''',
)
old = '''            status.text = f"React widget value: {data.get('value', 0)}"'''
assert old in s
s = s.replace(old, """            status.text = describe(int(data.get("value", 0)))""")
old = """props={"label": "Increment", "start": 0}"""
assert old in s
s = s.replace(old, """props={"label": "Add one", "start": 40}""")
p.write_text(s, encoding="utf-8")
Path("tests/test_user_change.py").write_text(
    '''"""Tests of the F10 user change."""

from react_app.app import describe


def test_describe() -> None:
    assert describe(41) == "React widget value: 41 (odd)"
    assert describe(42).endswith("(even)")
''',
    encoding="utf-8",
)
