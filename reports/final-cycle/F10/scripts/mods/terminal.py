# ruff: noqa: E501 (long lines are code text written verbatim into the app)
"""F10 user change for a terminal-console app: TERMINAL_APP_DIR picks the
folder the shell starts in."""

from pathlib import Path

p = Path("terminal_app/shell.py")
s = p.read_text(encoding="utf-8")
old = """    env = os.environ if env is None else env
    home = env.get("HOME")"""
assert old in s
s = s.replace(
    old,
    """    env = os.environ if env is None else env
    chosen = env.get("TERMINAL_APP_DIR")  # user change (F10)
    if chosen and Path(chosen).is_dir():
        return Path(chosen)
    home = env.get("HOME")""",
)
p.write_text(s, encoding="utf-8")
Path("tests/test_user_change.py").write_text(
    '''"""Tests of the F10 user change."""

from pathlib import Path

from terminal_app.shell import start_dir


def test_terminal_app_dir_wins(tmp_path: Path) -> None:
    assert start_dir({"TERMINAL_APP_DIR": str(tmp_path), "HOME": "/"}) == tmp_path
    assert start_dir({"TERMINAL_APP_DIR": str(tmp_path / "missing"), "HOME": str(tmp_path)}) == tmp_path
''',
    encoding="utf-8",
)
