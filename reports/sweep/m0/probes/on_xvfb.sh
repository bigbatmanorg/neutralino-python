#!/bin/sh
# Run a command on a private Xvfb display, never the user's session.
# usage: on_xvfb.sh <command> [args...]
set -eu
dir=$(mktemp -d)
trap 'kill "$xp" 2>/dev/null; rm -rf "$dir"' EXIT
Xvfb -displayfd 3 -nolisten tcp -screen 0 1280x800x24 3>"$dir/display" >"$dir/xvfb.log" 2>&1 &
xp=$!
i=0
while [ ! -s "$dir/display" ]; do
  i=$((i + 1)); [ "$i" -gt 100 ] && { cat "$dir/xvfb.log"; exit 1; }
  sleep 0.1
done
DISPLAY=":$(cat "$dir/display")"
export DISPLAY
unset WAYLAND_DISPLAY
GDK_BACKEND=x11 XDG_SESSION_TYPE=x11 "$@"
