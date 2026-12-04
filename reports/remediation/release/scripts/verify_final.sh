#!/bin/bash
# R1.13: install the wheel and the sdist independently outside the repository,
# offline (own network namespace) with no Node on PATH, then:
#  1. CLI + real apps (as P11.03): runtime install, exports, python-ui and
#     hybrid templates rendered on a private Xvfb, portable build;
#  2. the repository's real-runtime suites for custom frontends, packaging,
#     updates and rollback, run by the INSTALLED package's interpreter
#     (neutralino imported from the venv, not src/).
# usage: verify_final.sh REPO DIST_DIR OUT_DIR
set -u
REPO=$1; DIST=$2; OUT=$3; REL=$(cd "$(dirname "$0")" && pwd)
ZIP=$REPO/.upstream/dl/neutralinojs-v6.11.0.zip
mkdir -p "$OUT"
for kind in wheel sdist; do
  case $kind in wheel) ART=$(ls "$DIST"/*.whl);; sdist) ART=$(ls "$DIST"/*.tar.gz);; esac
  R="$OUT/$kind root ✓"; rm -rf "$R"; mkdir -p "$R"; LOG="$OUT/$kind.log"; : > "$LOG"
  say() { echo "### $*" >> "$LOG"; }
  uv venv -q --python 3.13 "$R/venv" >> "$LOG" 2>&1
  say "install $kind offline (unshare -rn): $(basename "$ART") sha256 $(sha256sum "$ART" | cut -c1-64)"
  unshare -rn uv pip install --offline --python "$R/venv/bin/python" "$ART" >> "$LOG" 2>&1; echo "exit $?" >> "$LOG"
  mkdir -m 700 "$R/home"; mkdir "$R/nobin"
  for t in sh bash dash env uname ls cat cp mkdir rm chmod mv sed grep tar gzip curl import identify xwd xdotool Xvfb dbus-launch python3; do
    p=$(command -v $t) && ln -s "$p" "$R/nobin/$t"; done
  rm -f "$R/nobin/python3"; ln -s "$R/venv/bin/python" "$R/nobin/python3"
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
  run neutralino init "$R/vanilla app" --template vanilla --name "Vanilla App"
  exec 7< <(Xvfb -displayfd 1 -screen 0 1280x800x24 -nolisten tcp 2>/dev/null)
  XPID=$!; read -r -u 7 DNUM; DISPLAY_N=":$DNUM"
  say "Xvfb $DISPLAY_N pid $XPID"
  run neutralino doctor --json --smoke
  run python -I "$REL/smoke_app.py" "$R/my app/app.py" "$OUT/$kind-python-ui.png"
  run python -I "$REL/smoke_stable.py" "$R/hybrid app/app.py" "$OUT/$kind-hybrid.png"
  run neutralino build --project "$R/my app" --out "$R/build"
  run ls "$R/build"
  kill "$XPID"; wait "$XPID" 2>/dev/null; DISPLAY_N=
  # 2. repository suites with the installed package (tests need pytest; offline from the uv cache)
  say "install test tools offline"
  unshare -rn uv pip install --offline --python "$R/venv/bin/python" pytest pytest-asyncio pytest-xdist >> "$LOG" 2>&1; echo "exit $?" >> "$LOG"
  say "suites (cwd = repo, neutralino from the venv)"
  (cd "$REPO" && env -u VIRTUAL_ENV PATH="$R/venv/bin:/usr/bin:/bin" NEUTRALINO_TEST_EXPECT_INSTALLED="$R/venv" \
     "$R/venv/bin/python" -c "import neutralino,sys; assert neutralino.__file__.startswith(sys.argv[1]), neutralino.__file__; print('neutralino from', neutralino.__file__)" "$R/venv" \
   && cd "$REPO" && env -u VIRTUAL_ENV PATH="$R/venv/bin:/usr/bin:/bin" "$R/venv/bin/python" -m pytest -q -p no:cacheprovider -n 4 \
     tests/e2e/test_custom_frontend_bridge.py tests/e2e/test_updates_e2e.py tests/e2e/test_managed_updates_e2e.py \
     tests/integration/test_packaging_native.py tests/integration/test_example_updater.py tests/e2e/test_examples.py \
     tests/ui/test_ui001_native.py tests/unit/updates/test_install_sh.py \
     tests/ui/test_explorer_native.py tests/ui/test_display_behaviour_native.py \
     tests/unit/ui/test_ui_assets.py tests/unit/ui/test_ui_tables_p04.py tests/unit/ui/test_ui_forms_p04.py tests/unit/ui/test_ui_session.py \
     tests/unit/updates/test_semver_config_manifest.py tests/unit/updates/test_layout_launcher.py) >> "$LOG" 2>&1; echo "exit $?" >> "$LOG"
done
