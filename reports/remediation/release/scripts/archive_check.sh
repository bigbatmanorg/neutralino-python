#!/bin/bash
# Source-archive maintenance check: git archive HEAD, no .git, run REVIEW_PROMPT step 6 checks.
set -u
REPO=$1; OUT=$2
rm -rf "$OUT"; mkdir -p "$OUT/src"
git -C "$REPO" archive --format=tar HEAD | tar -x -C "$OUT/src"
cd "$OUT/src" || exit 1
test ! -e .git || { echo "has .git"; exit 1; }
cp -a "$REPO/.upstream" .upstream   # pinned, sha-verified downloads (fetch_upstream would re-download the same)
uv run --no-project python tools/build_dist.py --prepare-only > "$OUT/prepare.log" 2>&1; echo "prepare exit $?"
uv sync --frozen -q > "$OUT/sync.log" 2>&1; echo "sync exit $?"
fail=0
for t in inventory/author_inventory.py inventory/check_inventory.py generate_api.py generate_explorer.py generate_catalogue.py generate_docs.py sync_bridge.py verify_provenance.py freeze_coverage.py close_coverage.py generate_ui.py emoji_data.py build_assets.py inventory/scan_upstream.py inventory/author_contracts.py; do
  a=--check; [ "$t" = inventory/check_inventory.py ] && a=; if uv run python tools/$t $a >> "$OUT/checks.log" 2>&1; then echo "ok   $t"; else echo "FAIL $t"; fail=1; fi
done
exit $fail
