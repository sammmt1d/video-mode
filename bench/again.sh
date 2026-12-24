#!/bin/bash
# again.sh <finished runs> <new folder>: repeat only the picture stages with the current code, keeping speech and text readings
cd "$(dirname "$0")"; mkdir -p "$2"; V=$(grep -oP '^VERSION = \K\d+' ../skills/video-mode/scripts/vx.py)
for d in "$1"/*.vx; do n=$(basename "$d" .vx); rm -rf "$2/$n.vx"; cp -r "$d" "$2/"; rm -rf "$2/$n.vx/"{zoom,sheets,review.json}
  echo "{\"embedded\": $V, \"text\": $V, \"audio\": $V}" > "$2/$n.vx/state.json"; bash ../skills/video-mode/scripts/vx run "work/clips/$n.mp4" -o "$2/$n.vx" > "$2/$n.log" 2>&1 || echo "$n FAILED"; done
