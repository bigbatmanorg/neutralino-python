"""F10 user change for an app with the updates feature: a self-hosted
(loopback) manifest, the running version on the page and a manual check.
Usage: python3 update.py <manifest-url> <version> <greeting-word>"""

import re
import sys
from pathlib import Path

url, version, word = sys.argv[1:4]
p = Path("app.toml")
s = p.read_text(encoding="utf-8")
s = s.replace(
    'provider = "github"\nrepository = "example/update-app"\n', f'provider = "url"\nurl = "{url}"\n'
)
s = s.replace('provider = "url"\nurl = "', 'provider = "url"\nurl = "', 1)
s = re.sub(r'url = "http://127\.0\.0\.1:\d+/rel/manifest\.json"', f'url = "{url}"', s)
p.write_text(s, encoding="utf-8")
p = Path("pyproject.toml")
s = p.read_text(encoding="utf-8")
s = re.sub(r'^version = ".*"$', f'version = "{version}"', s, count=1, flags=re.M)
p.write_text(s, encoding="utf-8")
p = Path("update_app/app.py")
s = p.read_text(encoding="utf-8")
s = re.sub(r'return f"\w+, \{name', f'return f"{word}, {{name', s)
if "def check_now" not in s:
    old = """        ui.Button("Greet", on_click=greet)"""
    assert old in s
    s = s.replace(
        old,
        old
        + '''
        ui.Text(f"Running version {META.version}", fw=700)
        result = ui.Text("")

        def check_now() -> None:
            """User change (F10): a manual check of the release source."""
            from neutralino.updates import UpdateManager

            try:
                manager = UpdateManager.from_environment()
            except Exception as e:  # noqa: BLE001 (shown on the page)
                result.text = f"Updates unavailable here: {e}"
                return
            result.text = manager.check_quietly().message

        ui.Button("Check for updates", variant="light", on_click=check_now)''',
    )
p.write_text(s, encoding="utf-8")
