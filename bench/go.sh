#!/usr/bin/env bash
# go.sh <out folder> <clip>...   run the tool as it is now on benchmark clips, one after another, and show timings
cd "$(dirname "$0")"; o=$1; shift; mkdir -p "$o"; P=$HOME/.cache/video-mode/venv/bin/python; V="$o/vx_$$.py"; cp ../skills/video-mode/scripts/vx.py "$V"   # frozen copy, so edits made meanwhile do not leak in
for c in "$@"; do export OMP_NUM_THREADS=${THREADS:-}; [ -n "$OMP_NUM_THREADS" ] || unset OMP_NUM_THREADS; f=$(ls work/clips/$c.m* | grep -v json | head -1); rm -rf "$o/$c.vx"; s=$(date +%s.%N); $P -I "$V" run "$f" -o "$o/$c.vx" > "$o/$c.log" 2>&1 || tail -5 "$o/$c.log"
echo "$c $(echo "$(date +%s.%N)-$s" | bc | cut -c1-5)s | $(grep -E 'checked|sheet\(s\)|text line|whole frames read|track' "$o/$c.log" | sed 's/\[vx\] *//' | tr '\n' ';')"; done
rm -f "$V"
