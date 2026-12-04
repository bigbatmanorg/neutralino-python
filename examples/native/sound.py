"""Playing a sound: Neutralino has no audio API, so use an HTML audio element.

Run: uv run python examples/native/sound.py

There is no native route that plays sound, and this example calls none
(``ROUTES`` is empty apart from the SDK minimum). Python generates three short
sine tones as WAV files with the standard ``wave`` module, adds them to the
page assets (``add_asset``: served by the application's own web server) and
the page plays them with ``<audio>`` elements through ``ui.Html``. A tone can
also be played from a button in the page by the audio element's own controls;
Python cannot start playback by itself, only the page can (a browser rule: a
user gesture is needed). A Web Audio ``AudioContext`` beep would need script
in the page (a ``CustomComponent`` with a JavaScript module); it is not part of
this example.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import math
import struct
import tempfile
import wave
from pathlib import Path

from neutralino import ui

ROUTES: list[str] = []
TONES = {"A4": 440.0, "E5": 659.25, "A5": 880.0}
RATE = 22050
SECONDS = 0.4


def write_tone(path: Path, hz: float) -> Path:
    """A mono 16-bit WAV with a sine tone of ``hz`` with short fades."""
    frames = int(RATE * SECONDS)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        fade = int(RATE * 0.02)
        for i in range(frames):
            gain = min(1.0, i / fade, (frames - i) / fade)
            f.writeframes(
                struct.pack("<h", int(12000 * gain * math.sin(2 * math.pi * hz * i / RATE)))
            )
    return path


def build(app: ui.AsyncApplication, root: Path, route: str = "/") -> dict[str, ui.Component]:
    """``root`` holds the generated tones; it must be one of the app's ``asset_roots``."""
    root.mkdir(parents=True, exist_ok=True)
    players: dict[str, ui.Component] = {}

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Sound", order=3)
        ui.Text("Press play on a tone. Neutralino has no native audio call.", size="sm")
        for name, hz in TONES.items():
            url = app.add_asset(write_tone(root / f"{name}.wav", hz), f"{name}.wav")
            ui.Text(f"{name} ({hz:g} Hz)")
            players[name] = ui.Html(
                f'<audio controls preload="auto" src="{url}"></audio>', trusted=True
            )
    return dict(players)


def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="neutralino-sound-"))
    app = ui.AsyncApplication(
        title="Sound",
        width=420,
        height=360,
        profile="custom",
        native_allow_list=ROUTES,
        asset_roots=[root],  # generated files live outside the app directory
    )
    build(app, root)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()
