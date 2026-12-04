# P04.07 data/card blocks (branch p04-blocks-data)

Blocks: StatsCard, StatsGrid, InfoCard, UserCard, UsersTable, DashboardGrid, TableBlock,
EmptyState, FilterPanel (alias of ui.FilterPanel) in `src/neutralino/ui/blocks/_data.py`.

Commands (all exit 0): `nice -n 10 uv run pytest -q -p no:cacheprovider tests/unit/ui
tests/ui/test_blocks_data_native.py tests/ui/test_schema_native.py` (1795 passed, pytest.log);
`uv run python tools/close_coverage.py --phases P04` (close_coverage.log: no GAP line for these
blocks; remaining GAPs belong to other blocks); ruff check / format --check / pyright (lint.log).
