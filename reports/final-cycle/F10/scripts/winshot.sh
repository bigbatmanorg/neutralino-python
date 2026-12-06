#!/bin/sh
# winshot.sh <workdir> <window-name-regex> <out.png> <command...>
# Start <command> in its own process group in <workdir> on $DISPLAY (a private Xvfb),
# wait for a window named <regex>, resize it, wait until two screenshots match,
# save <out.png>, leave the app running and print its PID (caller stops it with stop.sh),
# unless KEEP=0, then stop it here.
set -eu
wd=$1; name=$2; out=$3; shift 3
log=${out%.png}.log
cd "$wd"
# A non-interactive shell starts background jobs with SIGINT ignored; restore it,
# since neutralino run forwards a SIGTERM to the app as SIGINT.
setsid python3 -c 'import os,signal,sys; signal.signal(signal.SIGINT, signal.SIG_DFL); os.execvp(sys.argv[1], sys.argv[1:])' "$@" >"$log" 2>&1 &
pid=$!
echo "$pid" >"${out%.png}.pid"
t=$(( $(date +%s) + ${WAIT:-90} ))
wid=""
while [ -z "$wid" ]; do
  if [ "$(date +%s)" -gt "$t" ] || ! kill -0 "$pid" 2>/dev/null; then echo "no window '$name' (pid $pid)" >&2; tail -20 "$log" >&2; kill -TERM -"$pid" 2>/dev/null || true; exit 1; fi
  wid=$(xdotool search --onlyvisible --name "$name" 2>/dev/null | head -1 || true)
  [ -n "$wid" ] || sleep 0.5
done
xdotool windowsize "$wid" ${SIZE:-1100 760} windowmove "$wid" 0 0 2>/dev/null || true
echo "$wid" >"${out%.png}.wid"
prev=""; t=$(( $(date +%s) + 30 ))
sleep 1.5
while :; do
  import -display "$DISPLAY" -window root "$out.tmp.png"
  if [ -n "$prev" ] && cmp -s "$out.tmp.png" "$prev"; then break; fi
  [ -n "$prev" ] && mv "$out.tmp.png" "$prev" || { prev="$out.prev.png"; mv "$out.tmp.png" "$prev"; }
  [ "$(date +%s)" -gt "$t" ] && break
  sleep 1
done
mv "$prev" "$out"; rm -f "$out.tmp.png"
echo "$pid"
