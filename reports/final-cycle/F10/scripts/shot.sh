#!/bin/sh
# shot.sh <out.png> [settle-seconds]: screenshot the private display after it is stable.
out=$1; sleep "${2:-1}"
prev=""; t=$(( $(date +%s) + 20 ))
while :; do
  import -display "$DISPLAY" -window root "$out.tmp.png"
  if [ -n "$prev" ] && cmp -s "$out.tmp.png" "$prev"; then break; fi
  prev="$out.prev.png"; mv "$out.tmp.png" "$prev"
  [ "$(date +%s)" -gt "$t" ] && break
  sleep 1
done
mv "$out.tmp.png" "$out" 2>/dev/null || mv "$prev" "$out"; rm -f "$out.prev.png" "$out.tmp.png"
