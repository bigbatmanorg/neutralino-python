"""Without the [streaming] extra: the decoders work, a client names the extra."""

from __future__ import annotations

import subprocess
import sys
import textwrap


def test_decoders_import_without_httpx2_and_clients_name_the_extra() -> None:
    code = textwrap.dedent(
        """
        import sys
        sys.modules["httpx2"] = None  # import httpx2 now raises ImportError
        from neutralino.errors import UnsupportedError
        from neutralino.streaming import SSEClient, SSEDecoder, SyncSSEClient
        assert [e.data for e in SSEDecoder().feed(b"data: hi\\n\\n")] == ["hi"]
        for make in (SSEClient, SyncSSEClient):
            try:
                make()
            except UnsupportedError as exc:
                assert "neutralino-python[streaming]" in str(exc), exc
            else:
                raise AssertionError(f"{make.__name__} worked without httpx2")
        assert "httpx2" not in [m for m in sys.modules if sys.modules[m] is not None]
        print("ok")
        """
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=False
    )
    assert out.returncode == 0 and out.stdout.strip() == "ok", out.stderr
