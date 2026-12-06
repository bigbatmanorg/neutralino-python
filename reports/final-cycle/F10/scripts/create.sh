#!/bin/sh
# create.sh <dir> <template> [init options...]: neutralino init from the installed SDK,
# point the project at the SDK wheel file (no index), uv sync, run the generated tests,
# validate. Needs $WHL and the installed neutralino on PATH (env.sh).
set -eu
dir=$1; tpl=$2; shift 2
neutralino init "$dir" --template "$tpl" "$@" >"$dir.init.log" 2>&1 || { cat "$dir.init.log"; exit 1; }
printf '\n[tool.uv.sources]\nneutralino-python = { path = "%s" }\n' "$WHL" >>"$dir/pyproject.toml"
cd "$dir"
uv sync >../"$dir.sync.log" 2>&1 || { tail ../"$dir.sync.log"; exit 1; }
grep -q "$(basename "$WHL")" .venv/lib/python*/site-packages/neutralino_python-*.dist-info/direct_url.json
uv run pytest -q >../"$dir.pytest.log" 2>&1; echo "pytest: $(tail -1 ../"$dir.pytest.log")"
uv run neutralino validate >../"$dir.validate.log" 2>&1; echo "validate: $(tail -1 ../"$dir.validate.log")"
