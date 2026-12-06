#!/bin/sh
# stop.sh <pid>: SIGTERM the process started by winshot.sh, wait for it and all its
# descendants (recorded before the signal), then SIGTERM/SIGKILL whatever is left.
pid=$1
desc() { for c in $(pgrep -P "$1"); do echo "$c"; desc "$c"; done; }
all="$pid $(desc "$pid")"
kill -TERM "$pid" 2>/dev/null || true
alive() { for p in $all; do kill -0 "$p" 2>/dev/null && echo "$p"; done; }
t=$(( $(date +%s) + 20 ))
while [ -n "$(alive)" ] && [ "$(date +%s)" -le "$t" ]; do sleep 0.3; done
left=$(alive)
if [ -n "$left" ]; then echo "escalating for: $left"; kill -TERM $left 2>/dev/null; sleep 3; kill -KILL $(alive) 2>/dev/null; sleep 0.5; fi
[ -z "$(alive)" ] && echo "stopped $pid and descendants" || echo "LEFT OVER: $(alive)"
