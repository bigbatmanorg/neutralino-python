"""Real-runtime smoke for every contract family: each example mounts in the
WebView without error boundaries, unknown-component markers or console/CSP
errors, and rendered components carry their ``data-ui-id``.

Adapters without visible DOM by design (closed overlays, app-module custom
components) are checked in the store only; their behaviour has dedicated tests.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from tests.support import native
from tests.ui.contract_examples import build, examples, families
from tests.ui.support import DRIVER, drive, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

FAMILIES = families()
NO_DOM_ADAPTERS = {"overlay", "custom"}


def _dom_expected(c: dict[str, Any], ex: dict[str, Any]) -> bool:
    if c["renderer"]["adapter"] in NO_DOM_ADAPTERS or c["renderer"].get("no_dom"):
        return False
    return ex.get("props", {}).get("visible", True) is not False


@pytest.mark.parametrize("family", sorted(FAMILIES))
async def test_family_examples_render(
    family: str, sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = ui.AsyncApplication(title=f"family {family}", runtime=runtime_bin, env=sandbox.env())
    app.add_js_module(DRIVER)
    built: list[tuple[str, str, bool]] = []
    with app.page("/"), ui.Stack(gap="xs") as root:
        for c in FAMILIES[family]:
            for i, ex in examples(c):
                comp = root.add(build(c, ex))
                built.append((f"{c['name']}[{i}]", comp.id, _dom_expected(c, ex)))
    assert built, f"family {family} has no examples"
    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_driver(s)
        await s.drain()
        ids = [b[1] for b in built]
        r: dict[str, Any] = {}
        for _ in range(100):  # lazy adapters (charts, editors) load asynchronously
            r = await drive(s, "smoke", ids=ids)
            want_dom = {i for _, i, d in built if d}
            if want_dom <= set(r["inDom"]) or r["uiErrors"] or r["errors"]:
                break
            await asyncio.sleep(0.1)
        missing_store = [n for n, i, _ in built if i not in r["inStore"]]
        missing_dom = [n for n, i, d in built if d and i not in r["inDom"]]
        assert not r["uiErrors"], r["uiErrors"]
        assert not r["errors"], r["errors"]
        assert not missing_store, missing_store
        assert not missing_dom, missing_dom
    finally:
        await app.shutdown()
