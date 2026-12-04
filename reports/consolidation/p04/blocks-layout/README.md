# P04.07 layout blocks evidence (branch p04-blocks-layout)

Blocks (src/neutralino/ui/blocks/_layout.py): Sidebar, Header, Footer, UserMenu,
LanguagePicker, SettingsPanel, InputBlock, LabeledSlider, ChoiceCard, ActionButton, SplitButton.

Commands (all run in the worktree, `nice -n 10`):
- `uv run pytest -q -p no:cacheprovider tests/unit/ui tests/ui/test_blocks_layout_native.py` -> 1810 passed (42 unit + 3 native for these blocks); see pytest.txt
- `uv run python tools/close_coverage.py --phases P04` -> no GAP line targets these blocks (close_coverage.txt: remaining GAPs belong to other block files)
- `uv run ruff check . && uv run ruff format --check . && uv run pyright` -> clean (lint.txt)
