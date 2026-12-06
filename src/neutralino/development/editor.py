"""Open a project file in the user's editor, only when the user asks (F06-03).

``$VISUAL``, then ``$EDITOR`` (split like a shell), else the desktop's opener
(``xdg-open``, ``open -t``, or the Windows "edit" verb, else Notepad); a file
is opened for editing, never run. The path must lie
inside the project; the editor is started detached and never waited for.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from ..errors import ValidationError

__all__ = ["editor_argv", "open_in_editor"]

# Editors that take ``+LINE FILE``; VS Code and friends take ``-g FILE:LINE``.
_PLUS_LINE = frozenset({"vi", "vim", "nvim", "nano", "emacs", "emacsclient", "gedit", "micro"})
_GOTO = frozenset({"code", "codium", "code-insiders", "cursor"})


def editor_argv(
    path: Path, line: int | None = None, env: dict[str, str] | None = None
) -> list[str]:
    """The command that opens ``path`` (at ``line``) for ``env``."""
    env = dict(os.environ if env is None else env)
    for var in ("VISUAL", "EDITOR"):
        value = env.get(var, "").strip()
        if value:
            argv = shlex.split(value, posix=sys.platform != "win32")
            name = Path(argv[0]).name.lower().removesuffix(".exe")
            if line is not None and name in _GOTO:
                return [*argv, "-g", f"{path}:{line}"]
            if line is not None and name in _PLUS_LINE:
                return [*argv, f"+{line}", str(path)]
            return [*argv, str(path)]
    # Open for editing, never run: plain ``open`` would run a ``.command`` or an
    # app, the Windows default verb a ``.py``, ``.bat`` or ``.exe``. xdg-open
    # never runs the file itself: it hands it to the handler of its MIME type.
    if sys.platform == "darwin":
        return ["open", "-t", str(path)]  # the default text editor
    if sys.platform == "win32":
        return []  # os.startfile(path, "edit"), else notepad.exe
    return ["xdg-open", str(path)]


def open_in_editor(root: Path, path: str | Path, line: object = None) -> list[str]:
    """Open ``path`` (relative to ``root`` or absolute inside it). Returns the
    argv that was started (``[]`` for the Windows "edit" verb)."""
    root = Path(root).resolve()
    target = (root / path).resolve()
    if target != root and root not in target.parents:
        raise ValidationError(f"{path} is outside the project {root}")
    if not target.exists():
        raise FileNotFoundError(f"{target} does not exist")
    if line is not None and (not isinstance(line, int) or isinstance(line, bool) or line < 1):
        raise ValidationError("line must be a positive integer")
    argv = editor_argv(target, line if isinstance(line, int) else None)
    if not argv:  # Windows: the "edit" verb, never the default "open" (it runs scripts)
        try:
            os.startfile(target, "edit")  # type: ignore[attr-defined]  # noqa: S606
            return []
        except OSError:  # no edit verb registered for this file type
            argv = ["notepad.exe", str(target)]
    if shutil.which(argv[0]) is None:
        raise FileNotFoundError(
            f"{argv[0]} is not on PATH; set VISUAL or EDITOR to your editor's command"
        )
    proc = subprocess.Popen(
        argv,
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=sys.platform != "win32",
    )
    # Never waited for by the caller; a daemon thread reaps it (no zombie).
    threading.Thread(target=proc.wait, name="editor-reaper", daemon=True).start()
    return argv
