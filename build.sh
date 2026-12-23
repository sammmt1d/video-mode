#!/usr/bin/env bash
# Make video-mode.plugin (the file to upload or save in Claude) next to this folder, and check it.
set -euo pipefail; cd "$(dirname "$0")"; out="${1:-../video-mode.plugin}"; rm -f "$out"
bash -n skills/video-mode/scripts/setup.sh; python3 -m py_compile skills/video-mode/scripts/vx.py; python3 -c "import json; json.load(open('.claude-plugin/plugin.json'))"
python3 - "$out" <<'P'
import sys, zipfile
F = [".claude-plugin/plugin.json", "README.md", "skills/video-mode/SKILL.md", *(f"skills/video-mode/scripts/{n}" for n in ("setup.sh", "vx", "vx.py"))]
with zipfile.ZipFile(sys.argv[1], "w", zipfile.ZIP_DEFLATED) as z:
    for f in F: z.write(f)
print(sys.argv[1], *(f"{i.file_size:8} {i.filename}" for i in zipfile.ZipFile(sys.argv[1]).infolist()), sep="\n")
P
