"""E2E harness routes on top of each example's own least-privilege list.

The harness (not the examples) focuses windows, sends keys and reads titles.
Those routes are added to the SDK minimum for these tests only, so every
example still runs with exactly the routes it declares plus these.
"""

from __future__ import annotations

import pytest

from neutralino import config as config_mod

HARNESS_ROUTES = ("computer.sendKey", "window.focus", "window.getTitle")


@pytest.fixture(autouse=True)
def harness_native_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        config_mod, "SDK_NATIVE_ALLOW_LIST", (*config_mod.SDK_NATIVE_ALLOW_LIST, *HARNESS_ROUTES)
    )
