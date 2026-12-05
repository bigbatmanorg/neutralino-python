"""Process sessions: programs on a pseudo-terminal or on pipes, owned by the app.

``TerminalSession`` runs a program on a PTY (POSIX) or ConPTY (Windows, needs
``pip install "neutralino-python[terminal]"``); ``ProcessSession`` runs it with
separate stdout and stderr pipes. Both take an argv list (never a shell
string), an explicit ``cwd``, and share one lifecycle::

    from neutralino.process import TerminalSession

    with TerminalSession(["bash", "--norc", "-i"], cwd=workspace) as term:
        term.start()
        term.write("echo hello\\n")
        print(term.read(timeout=1.0))
    # leaving the block closed it: the shell and everything it started are gone

Output is pulled with ``read()``; while it is not read, the program blocks on
a full buffer (memory stays bounded, nothing is dropped). ``close()`` stops
the program and every process it started (POSIX: the processes of its
session; Windows: its Job object) and is idempotent; live sessions are
closed at interpreter exit. Processes that leave the session on purpose
(daemons calling ``setsid``) are out of reach.

This package is imported only on demand: ``import neutralino`` and
``neutralino.ui`` do not load it.
"""

from __future__ import annotations

from ._core import ExitInfo, ProcessError, ProcessState
from ._sessions import ProcessSession, TerminalSession

__all__ = ["ExitInfo", "ProcessError", "ProcessSession", "ProcessState", "TerminalSession"]
