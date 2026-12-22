#!/usr/bin/env bash
# go.sh <out folder> <clip>...   run the current tool on benchmark clips, one after another, and show timings
cd "$(dirname "$0")"; o=$1; shift; mkdir -p "$o"; P=$HOME/.cache/video-mode/venv/bin/python
for c in "$@"; do f=$(ls work/clips/$c.m* | head -1); rm -rf "$o/$c.vx"; s=$(date +%s.%N); $P -I ../skills/video-mode/scripts/vx.py run "$f" -o "$o/$c.vx" > "$o/$c.log" 2>&1 || tail -5 "$o/$c.log"
echo "$c $(echo "$(date +%s.%N)-$s" | bc | cut -c1-5)s | $(grep -E 'checked|sheet\(s\)|text line|whole frames read|track' "$o/$c.log" | sed 's/\[vx\] *//' | tr '\n' ';')"; done
