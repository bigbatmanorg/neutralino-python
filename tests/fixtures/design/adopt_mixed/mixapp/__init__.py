"""An app mixing adoptable and code-managed pages (adoption fixture).

Importing this package writes ``IMPORTED`` next to it: the adoption tests
assert that file never appears (adopt never imports or runs project code).
"""

from pathlib import Path

Path(__file__).with_name("IMPORTED").write_text("imported\n", encoding="utf-8")
