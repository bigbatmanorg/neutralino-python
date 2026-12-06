#!/bin/sh
# Opt-in Linux Wayland gate (F09-02): the Wayland smoke and the Designer,
# Terminal and streaming/LogViewer flows (tests/e2e/test_wayland_*.py) on a
# private, headless KWin. Not part of tools/check_all.sh.
#
# Isolation: KWin renders to a virtual framebuffer (--virtual), with its own
# socket in a new private XDG_RUNTIME_DIR, its own D-Bus session bus
# (dbus-run-session) and a temporary HOME/XDG config; DISPLAY, WAYLAND_DISPLAY,
# XAUTHORITY and the session bus of the calling desktop are removed first, so
# nothing here can reach the user's own session. The tests start their
# windows on that socket only.
#
# Usage: sh tools/wayland_gate.sh [extra pytest arguments]
# Exit: pytest's status; 2 when kwin_wayland, dbus-run-session or .venv is missing.
set -eu
cd "$(dirname "$0")/.."
repo=$(pwd)
for tool in kwin_wayland dbus-run-session; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "wayland_gate: $tool is not installed (Blocked: no private Wayland compositor)" >&2
    exit 2
  fi
done
python=$repo/.venv/bin/python
if [ ! -x "$python" ]; then
  echo "wayland_gate: no .venv (run: uv sync --locked)" >&2
  exit 2
fi

run=$(mktemp -d "${TMPDIR:-/tmp}/neutralino-wayland-XXXXXX")
chmod 700 "$run"
cleanup() { rm -rf "$run"; }
trap cleanup EXIT INT TERM
mkdir -p "$run/home"
: >"$run/.neutralino-wayland-gate" # the tests refuse any other runtime directory

# The session the compositor runs: pytest on its socket, the extra arguments
# read from a file (kwin's --exit-with-session takes one command), output and
# status written to files (kwin's own exit status does not carry them).
: >"$run/args"
for a in "$@"; do printf '%s\n' "$a" >>"$run/args"; done
cat >"$run/session.sh" <<'SESSION'
#!/bin/sh
cd "$NEUTRALINO_GATE_REPO"
export NEUTRALINO_TEST_WAYLAND=1 NEUTRALINO_TEST_WAYLAND_PRIVATE=1 PYTHONWARNDEFAULTENCODING=1
run=$XDG_RUNTIME_DIR
set --
while IFS= read -r a; do set -- "$@" "$a"; done <"$run/args"
"$NEUTRALINO_GATE_PYTHON" -m pytest -q -p no:cacheprovider -rs \
  tests/e2e/test_wayland_smoke.py tests/e2e/test_wayland_flows.py "$@" >"$run/pytest.log" 2>&1
echo $? >"$run/status"
SESSION
chmod 700 "$run/session.sh"

env -u DISPLAY -u WAYLAND_DISPLAY -u WAYLAND_SOCKET -u XAUTHORITY -u DBUS_SESSION_BUS_ADDRESS \
  HOME="$run/home" XDG_CONFIG_HOME="$run/home/.config" XDG_DATA_HOME="$run/home/.local/share" \
  XDG_CACHE_HOME="$run/home/.cache" XDG_STATE_HOME="$run/home/.local/state" \
  XDG_RUNTIME_DIR="$run" NEUTRALINO_GATE_REPO="$repo" NEUTRALINO_GATE_PYTHON="$python" \
  dbus-run-session -- kwin_wayland --virtual --no-lockscreen --no-global-shortcuts \
  --socket neutralino-wl --width 1280 --height 1024 --exit-with-session "$run/session.sh" \
  >"$run/kwin.log" 2>&1 || true

[ -f "$run/pytest.log" ] && cat "$run/pytest.log"
if [ ! -f "$run/status" ]; then
  echo "wayland_gate: the session did not finish; compositor log:" >&2
  tail -n 40 "$run/kwin.log" >&2
  exit 1
fi
status=$(cat "$run/status")
echo "wayland_gate: pytest exit $status"
exit "$status"
