"""Reusable application blocks (P04.07): typed Python compositions of
``neutralino.ui`` components, catalogued in ``contracts/ui/blocks.json``.

Blocks hold no global state: each instance owns its components and exposes
typed props, values and events. Navigation/layout blocks live in ``_layout``,
data/cards blocks in ``_data``, interaction blocks built on P04.06 extensions in
``_interactive``.
"""

from __future__ import annotations

from ._data import *  # noqa: F403
from ._data import __all__ as _data_all
from ._interactive import *  # noqa: F403
from ._interactive import __all__ as _interactive_all
from ._layout import *  # noqa: F403
from ._layout import __all__ as _layout_all
from ._terminal import ProcessOutput as ProcessOutput
from ._terminal import TerminalPanel as TerminalPanel

__all__ = [*_layout_all, *_data_all, *_interactive_all, "ProcessOutput", "TerminalPanel"]  # pyright: ignore[reportUnsupportedDunderAll]
