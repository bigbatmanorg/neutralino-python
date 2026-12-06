"""F10 user change for a monitoring app: peak values in the status line."""

from pathlib import Path

p = Path("monitor_app/app.py")
s = p.read_text(encoding="utf-8")
old = """        return check(s, cpu_limit, memory_limit)
"""
assert old in s
s = s.replace(
    old,
    old
    + '''
    def peaks(self) -> str:
        """User change (F10): the highest CPU and memory of the history."""
        if not self.history:
            return "peaks: none yet"
        cpu = max(p["cpu"] for p in self.history)
        mem = max(p["memory"] for p in self.history)
        return f"peaks: CPU {cpu:.0f}%, memory {mem:.0f}%"
''',
)
old = '''status.text = f"Sample {len(mon.history)}; host load {shown}"'''
assert old in s
s = s.replace(
    old,
    """status.text = (
                    f"Sample {len(mon.history)}; host load {shown}; {mon.peaks()}"
                )""",
)
p.write_text(s, encoding="utf-8")
Path("tests/test_user_change.py").write_text(
    '''"""Tests of the F10 user change."""

from monitor_app.app import Monitor


def test_peaks() -> None:
    mon = Monitor()
    assert mon.peaks() == "peaks: none yet"
    for _ in range(5):
        mon.step(80, 75)
    top = max(p["cpu"] for p in mon.history)
    assert f"CPU {top:.0f}%" in mon.peaks()
''',
    encoding="utf-8",
)
