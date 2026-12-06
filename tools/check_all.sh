#!/bin/sh
# Release gate used before every commit. The checks stop at the first problem;
# the two test passes both run (see below).
# UV_CACHE_DIR=fresh: run the gate against a new uv cache warmed exactly as CI warms
# it (tools/warm_uv_cache.sh), so tests that only pass with a developer's warm cache
# fail here, not on CI. Needs the network for the warm step.
set -eu
cd "$(dirname "$0")/.."
if [ "${UV_CACHE_DIR:-}" = fresh ]; then
  fresh=$(mktemp -d "${TMPDIR:-/tmp}/neu-gate-uv.XXXXXX")
  trap 'rm -rf "$fresh"' EXIT
  export UV_CACHE_DIR="$fresh/cache"
  sh tools/warm_uv_cache.sh "$fresh"
fi
if [ ! -f src/neutralino/_data/renderer/manifest.json ]; then
  echo "renderer not built: run uv run --no-project python tools/build_dist.py --prepare-only" >&2
  exit 1
fi
uv sync --locked -q
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run python tools/inventory/author_inventory.py --check
uv run python tools/inventory/check_inventory.py >/dev/null
uv run python tools/generate_api.py --check
uv run python tools/generate_explorer.py --check
uv run python tools/generate_catalogue.py --check
uv run python tools/generate_docs.py --check
uv run python tools/sync_bridge.py --check
uv run python tools/freeze_coverage.py --check >/dev/null
uv run python tools/close_coverage.py --check >/dev/null
uv run python tools/designer_coverage.py --check
uv run python tools/generate_icons.py --check
uv run python tools/generate_ui.py --check
uv run python tools/emoji_data.py --check
uv run python tools/build_assets.py --check
if command -v npm >/dev/null 2>&1 && [ -d node_modules ]; then
  npm run --silent typecheck:renderer
  npm run --silent typecheck:designer
fi
if [ -d .upstream/core ]; then
  uv run python tools/inventory/scan_upstream.py --check
  uv run python tools/inventory/author_contracts.py --check
fi
# Parallel on all cores, then the window-geometry tests without parallel load:
# the pinned runtime runs window.* off the GTK main thread on Linux, and under
# load such a call can be lost (maintenance UPS-THREAD-001). With
# NEUTRALINO_RECORD_RESULTS set, the second pass merges into the first record.
# Text I/O in the package that relies on the locale encoding (cp1252 on
# Windows) emits EncodingWarning here, which pyproject turns into an error.
export PYTHONWARNDEFAULTENCODING=1
# Both passes always run, so one gate run (on CI: one 25-minute run) reports every
# failing test, not only the first pass's; the gate fails if either pass failed.
status=0
uv run pytest -q -n "${NEUTRALINO_TEST_WORKERS:-auto}" -m "not serial" "$@" || status=1
NEUTRALINO_RECORD_MERGE=1 uv run pytest -q -m serial "$@" || status=1
exit "$status"
