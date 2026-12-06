"""Writes the F10 user-change test for the update app."""

from pathlib import Path

Path("tests/test_user_change.py").write_text(
    '''"""Tests of the F10 user change: the self-hosted manifest source."""

from pathlib import Path

from neutralino.updates import load_config


def test_updates_come_from_a_loopback_manifest() -> None:
    config = load_config(Path(__file__).parents[1] / "app.toml")
    assert config.updates.enabled and config.updates.provider == "url"
    assert config.updates.url.startswith("http://127.0.0.1:")
''',
    encoding="utf-8",
)
