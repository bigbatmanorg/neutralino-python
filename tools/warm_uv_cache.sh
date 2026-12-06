#!/bin/sh
# Warm the uv cache ($UV_CACHE_DIR) with what the offline tests read from it.
# CI runs this after `uv sync --locked`; `UV_CACHE_DIR=fresh sh tools/check_all.sh`
# runs it on a new cache, so a local gate sees what CI sees. Needs the network.
#
#   sh tools/warm_uv_cache.sh WORKDIR
#
# - the SDK's dependencies as `uv pip install` resolves them (index data a developer
#   cache has, `uv sync` does not keep): the offline wheel-install tests;
# - pytest and the build backend that generated projects use;
# - a universal lock of a project with the SDK's dependencies: `uv run` in a
#   generated project locks for every platform (tzdata on Windows).
set -eu
cd "$(dirname "$0")/.."
work=${1:?usage: sh tools/warm_uv_cache.sh WORKDIR}
python=.venv/bin/python
[ -x "$python" ] || python=.venv/Scripts/python.exe
uv venv -q "$work/warm" --python "$python"
wpy="$work/warm/bin/python"
[ -x "$wpy" ] || wpy="$work/warm/Scripts/python.exe"
uv pip install -q --python "$wpy" -r pyproject.toml
uv pip install -q --python "$wpy" "pytest>=8" "uv_build>=0.13,<0.14"
mkdir -p "$work/lockwarm"
uv run --no-project python tools/warm_lock_project.py > "$work/lockwarm/pyproject.toml"
uv lock -q --project "$work/lockwarm"
