"""SEC-003: what ``commandAllowList`` really filters on the pinned runtime (v6.11.0).

Characterisation test on the real runtime (private Xvfb, sandbox HOME). The
"attack" only creates marker files in the test's own temporary directory.
Upstream ``helpers::tokenizeCommand`` refuses shell metacharacters outside
quotes but keeps ``$(...)`` inside double quotes, and ``/bin/sh -c`` then runs
the substitution (upstream issue neutralinojs#1835, open on 2026-12-04). The
test asserts the measured behaviour; it fails when a runtime upgrade changes
it, so maintenance record SEC-003 and docs/security.md get revisited.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from neutralino.errors import NativeError
from tests.support import native
from tests.support.apps import connected

pytestmark = pytest.mark.native


async def test_command_allow_list_checks_the_first_token_only(
    sandbox: native.Sandbox, tmp_path: Path
) -> None:
    cfg = native.default_config("browser", commandAllowList=["echo"])
    quoted, unquoted, single, direct = (tmp_path / n for n in ("q", "u", "s", "d"))
    async with connected(sandbox, mode="browser", config=cfg) as (_, c):
        # Allowed program, plain argument: runs.
        ok = await c.os.exec_command("echo ok")
        assert ok["stdOut"] == "ok\n" and ok["exitCode"] == 0

        # Program not in the list: refused.
        with pytest.raises(NativeError) as ei:
            await c.os.exec_command(f"touch {direct}")
        assert ei.value.code == "NE_OS_CMDNALW"

        # Unquoted command substitution: refused before the shell sees it.
        with pytest.raises(NativeError) as ei:
            await c.os.exec_command(f"echo $(touch {unquoted})")
        assert ei.value.code == "NE_OS_CMDNALW"

        # Single quotes: the shell prints the text, nothing runs.
        lit = await c.os.exec_command(f"echo '$(touch {single})'")
        assert lit["stdOut"] == f"$(touch {single})\n"

        # Double quotes: passes the allow list AND the shell runs the substitution.
        sub = await c.os.exec_command(f'echo "$(touch {quoted})"')
        assert sub["exitCode"] == 0

    assert quoted.exists(), "double-quoted $(...) no longer runs: re-check SEC-003 and docs"
    assert not unquoted.exists() and not single.exists() and not direct.exists()
