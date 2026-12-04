"""ADR-012 regression: an extension spawned by the runtime calls window.*
immediately after connecting. Without the automatic gate this crashed the
runtime (SIGSEGV) in 8 of 8 trials; with it the call waits and succeeds."""

from __future__ import annotations

import asyncio
import json
import sys
import textwrap

import pytest

from tests.support import native

pytestmark = pytest.mark.native

EXT = textwrap.dedent("""
    import asyncio, json, sys
    from neutralino import AsyncClient

    async def main():
        c = await AsyncClient.from_stdin()
        try:
            out = {"ok": True, "title": await c.window.get_title()}
        except Exception as e:
            out = {"ok": False, "err": repr(e)}
        open(sys.argv[1], "w").write(json.dumps(out))
        await c.close()

    asyncio.run(main())
""")


@pytest.mark.parametrize("trial", range(3))
async def test_early_window_call_from_spawned_extension(
    sandbox: native.Sandbox, trial: int
) -> None:
    root = native.make_root()
    try:
        (root / "ext.py").write_text(EXT)
        out = root / "out.json"
        cfg = native.default_config("window")
        cfg["extensions"] = [
            {"id": "org.np.race", "command": f'"{sys.executable}" "{root / "ext.py"}" "{out}"'}
        ]
        native.write_app(root, cfg)
        inst = await asyncio.to_thread(native.launch, root, sandbox, extension_id="org.np.race")
        try:
            for _ in range(300):
                if out.exists():
                    break
                await asyncio.sleep(0.05)
            assert json.loads(out.read_text()) == {"ok": True, "title": "neutralino-python tests"}
            assert inst.proc.poll() is None, "runtime must still be alive"
        finally:
            inst.stop()
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)
