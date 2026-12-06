"""F10 user change for a crud-sqlite app: a per-role count under the form."""

from pathlib import Path

p = Path("crud_app/store.py")
s = p.read_text(encoding="utf-8")
s = (
    s.rstrip("\n")
    + '''

    def count_by_role(self) -> dict[str, int]:
        """User change (F10): how many contacts have each role."""
        out: dict[str, int] = {}
        for row in self.list():
            role = str(row["role"])
            out[role] = out.get(role, 0) + 1
        return dict(sorted(out.items()))
'''
)
p.write_text(s, encoding="utf-8")
p = Path("crud_app/app.py")
s = p.read_text(encoding="utf-8")
old = """        status = ui.Text("")

        def reload() -> None:
            table.update(rows=db.list(search.value))"""
assert old in s
s = s.replace(
    old,
    """        status = ui.Text("")
        roles = ui.Text("")

        def summary() -> str:
            counts = db.count_by_role()
            return "Roles: " + (", ".join(f"{k} {v}" for k, v in counts.items()) or "none")

        def reload() -> None:
            table.update(rows=db.list(search.value))
            roles.text = summary()""",
)
old = """        search.on("change", lambda _e: reload())"""
assert old in s
s = s.replace(
    old,
    """        roles.text = summary()
        search.on("change", lambda _e: reload())""",
)
p.write_text(s, encoding="utf-8")
Path("tests/test_user_change.py").write_text(
    '''"""Tests of the F10 user change."""

from pathlib import Path

from crud_app.store import Store


def test_count_by_role(tmp_path: Path) -> None:
    db = Store(tmp_path / "c.sqlite")
    before = db.count_by_role()
    db.add("Kim Example", "f10-kim@example.test", "Analyst")
    db.add("Lee Example", "f10-lee@example.test", "Analyst")
    assert db.count_by_role()["Analyst"] == before.get("Analyst", 0) + 2
''',
    encoding="utf-8",
)
