"""``python -m neutralino.updates.launcher --app-dir DIR [-- ARGS]``.

Resolves the install pointer (trial, rollback, activation), then starts the
selected version's ``boot.py`` with its managed venv interpreter if present.
The implementation lives in :mod:`neutralino.updates._layout` (stdlib only),
which installers also copy to ``<root>/launcher.py``.
"""

from __future__ import annotations

import sys

from ._layout import main

__all__ = ["main"]

if __name__ == "__main__":
    sys.exit(main())
