#!/bin/sh
# build_and_shot.sh <project-dir> <window-name> <shot.png>
# neutralino build (portable) in the project, print the file count and a tree digest
# (sha256 over the sorted per-file sha256 list; SOURCE_DATE_EPOCH fixes built_at), copy the build to a neutral path
# ($DEMO/<name>) and start its run.sh from an unrelated cwd; screenshot when the
# window is up. Prints the app PID for stop.sh.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
proj=$(cd "$1" && pwd); name=$2; shot=$3
base=$(basename "$proj")
(cd "$proj" && uv run neutralino build >"$shot.build.log" 2>&1) || { cat "$shot.build.log" >&2; exit 1; }
out="$proj/dist/$base"
digest=$(cd "$out" && find . -type f ! -name '*.pyc' | LC_ALL=C sort | xargs -d '\n' sha256sum | sha256sum | cut -c1-64)
echo "artifact: dist/$base files=$(find "$out" -type f | wc -l) tree-sha256=$digest" >&2
rm -rf "${DEMO:?}/$base"; mkdir -p "$DEMO"; cp -a "$out" "$DEMO/$base"
# the system Python, not the SDK venv: the build must carry everything it needs
"$here/winshot.sh" / "$name" "$shot" env PATH=/usr/bin:/bin PYTHON="${APP_PYTHON:-/usr/bin/python3}" "$DEMO/$base/run.sh"
