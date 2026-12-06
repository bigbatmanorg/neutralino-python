"""F10 user change for an api-client app: a history of the last requests."""

from pathlib import Path

p = Path("api_app/client.py")
s = p.read_text(encoding="utf-8")
s = (
    s.rstrip("\n")
    + '''


def remember(history: list[str], line: str, keep: int = 5) -> list[str]:
    """User change (F10): newest first, at most ``keep`` entries."""
    return [line, *history][:keep]
'''
)
p.write_text(s, encoding="utf-8")
p = Path("api_app/app.py")
s = p.read_text(encoding="utf-8")
s = s.replace("from .client import ", "from .client import remember, ", 1)
assert "remember" in s
old = """        result = ui.JsonViewer({}, default_expand_depth=2)"""
assert old in s
s = s.replace(
    old,
    old
    + """
        past: dict[str, list[str]] = {"lines": []}
        history = ui.Text("History: none", styles={"whiteSpace": "pre"})""",
)
old = '''            status.text = f"HTTP {out['status']} in {out['ms']} ms"'''
assert old in s
s = s.replace(
    old,
    old
    + """
            past["lines"] = remember(
                past["lines"], f"{method.value} {url.value} -> {out['status']}"
            )
            history.text = "History:\\n" + "\\n".join(past["lines"])""",
)
p.write_text(s, encoding="utf-8")
Path("tests/test_user_change.py").write_text(
    '''"""Tests of the F10 user change."""

from api_app.client import remember


def test_remember_keeps_the_newest_five() -> None:
    h: list[str] = []
    for i in range(7):
        h = remember(h, str(i))
    assert h == ["6", "5", "4", "3", "2"]
''',
    encoding="utf-8",
)
