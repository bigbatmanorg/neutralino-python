#!/bin/bash
# P11.03: install the wheel and the sdist outside the repository, offline
# (own network namespace: loopback only), with no Node on PATH; prove CLI +
# real apps.
# usage: verify.sh DIST_DIR OUT_DIR
set -u
DIST=$1; OUT=$2; REL=$(cd "$(dirname "$0")" && pwd)
ZIP=$REPO/.upstream/dl/neutralinojs-v6.11.0.zip
mkdir -p "$OUT"
for kind in wheel sdist; do
  case $kind in wheel) ART=$(ls "$DIST"/*.whl);; sdist) ART=$(ls "$DIST"/*.tar.gz);; esac
  R="$OUT/$kind root ✓"; rm -rf "$R"; mkdir -p "$R"; LOG="$OUT/$kind.log"; : > "$LOG"
  say() { echo "### $*" >> "$LOG"; }
  uv venv -q --python 3.13 "$R/venv" >> "$LOG" 2>&1
  say "install $kind offline (unshare -rn): $(basename "$ART")"
  unshare -rn uv pip install --offline --python "$R/venv/bin/python" "$ART" >> "$LOG" 2>&1; echo "exit $?" >> "$LOG"
  mkdir -m 700 "$R/home"; mkdir "$R/nobin"
  for t in sh bash env uname ls cat cp mkdir rm chmod import identify xwd xdotool Xvfb dbus-launch; do
    p=$(command -v $t) && ln -s "$p" "$R/nobin/$t"; done
  ENV=(env -i HOME="$R/home" XDG_CACHE_HOME="$R/home/.cache" XDG_CONFIG_HOME="$R/home/.config"
       XDG_DATA_HOME="$R/home/.local/share" XDG_STATE_HOME="$R/home/.local/state"
       PATH="$R/venv/bin:$R/nobin" LANG=C.UTF-8 GDK_BACKEND=x11)
  run() { say "$*"; (cd "$R" && unshare -rn /bin/sh -c '/usr/bin/ip link set lo up && exec "$@"' sh "${ENV[@]}" DISPLAY="${DISPLAY_N:-}" "$@") >> "$LOG" 2>&1; echo "exit $?" >> "$LOG"; }
  run python -c "import shutil, neutralino; print('node on PATH:', shutil.which('node')); print(neutralino.__file__)"
  run neutralino --version
  run neutralino runtime install --archive "$ZIP" --offline
  run neutralino runtime path
  run neutralino components list --json
  run neutralino skills export "$R/skills"
  run neutralino docs export "$R/docs"
  run neutralino examples export crud "$R/crud"
  run neutralino init "$R/my app" --template python-ui --name "My App é"
  run neutralino init "$R/hybrid app" --template hybrid --name "Hybrid App"
  # private display for the GUI steps
  exec 7< <(Xvfb -displayfd 1 -screen 0 1280x800x24 -nolisten tcp 2>/dev/null)
  XPID=$!; read -r -u 7 DNUM; DISPLAY_N=":$DNUM"
  say "Xvfb $DISPLAY_N pid $XPID"
  run neutralino doctor --json --smoke
  run python -I "$REL/smoke_app.py" "$R/my app/app.py" "$OUT/$kind-python-ui.png"
  run python -I "$REL/smoke_app.py" "$R/hybrid app/app.py" "$OUT/$kind-hybrid.png"
  run neutralino build --project "$R/my app" --out "$R/build"
  run ls -R "$R/build"
  kill "$XPID"; wait "$XPID" 2>/dev/null; DISPLAY_N=
done
