"""The Designer (``neutralino designer``): a visual editor for design projects.

Development tooling, never imported by applications: the runtime and
``neutralino.ui`` do not load this package.
"""

from __future__ import annotations

from ._service import DesignerService, wire_page

__all__ = ["DesignerService", "wire_page"]
