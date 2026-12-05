#!/bin/sh
# Run wl_probe.py inside a private kwin_wayland --virtual session.
# usage: wl_run.sh <runtime-binary>
set -eu
here=$(cd "$(dirname "$0")" && pwd)
rt=$(mktemp -d)
chmod 700 "$rt"
# The session's document portal can still be unmounting when we exit.
trap 'rm -rf "$rt" 2>/dev/null || true' EXIT
log="$rt/kwin.log"
XDG_RUNTIME_DIR="$rt" dbus-run-session -- \
  kwin_wayland --virtual --no-lockscreen --socket np-wl --exit-with-session \
  "python3 -I $here/wl_probe.py --runtime $1 --kwin-log $log" >"$log" 2>&1 || true
grep '^{"case"' "$log" || { tail -20 "$log"; exit 1; }
