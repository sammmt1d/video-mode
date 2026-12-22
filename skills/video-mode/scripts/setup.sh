#!/usr/bin/env bash
# First-use install: Python packages from PyPI, speech/sound models from the sherpa-onnx GitHub releases.
# Safe to re-run. A model that cannot be fetched is reported and skipped; vx.py then lists it as a coverage gap.
set -uo pipefail
H="${VIDEO_MODE_HOME:-$HOME/.cache/video-mode}"; M="$H/models"; mkdir -p "$M"
say() { echo "[video-mode setup] $*"; }

if ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
  say "installing ffmpeg"
  if command -v apt-get >/dev/null && [ "$(id -u)" = 0 ]; then
    (apt-get update -qq && apt-get install -y -qq ffmpeg) >/dev/null 2>&1
  elif command -v brew >/dev/null; then brew install ffmpeg >/dev/null 2>&1; fi
  command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null || { say "ERROR: ffmpeg/ffprobe are required and could not be installed"; exit 1; }
fi

if [ ! -x "$H/venv/bin/python" ]; then
  say "creating Python environment"
  python3 -m venv "$H/venv" 2>/dev/null || { command -v uv >/dev/null && uv venv --seed -q "$H/venv"; } || { say "ERROR: could not create a Python environment"; exit 1; }
fi
"$H/venv/bin/python" -m pip install -q --disable-pip-version-check \
  numpy pillow opencv-python-headless onnxruntime rapidocr sherpa-onnx yt-dlp || { say "ERROR: Python packages failed to install"; exit 1; }

B=https://github.com/k2-fsa/sherpa-onnx/releases/download
ok=1
get() { # url, sha256, final path
  [ -e "$3" ] && return 0
  local f="$M/$(basename "$1")"
  say "downloading $(basename "$1")"
  if ! curl -fsSL --retry 4 -o "$f.part" "$B/$1"; then say "WARNING: could not download $1"; rm -f "$f.part"; ok=0; return 1; fi
  local got; got="$( (sha256sum "$f.part" 2>/dev/null || shasum -a 256 "$f.part") | cut -d' ' -f1)"
  if [ "$got" != "$2" ]; then say "WARNING: checksum mismatch for $1 (got $got), discarded"; rm -f "$f.part"; ok=0; return 1; fi
  mv "$f.part" "$f"
  case "$f" in *.tar.bz2) "$H/venv/bin/python" -I -c 'import sys,tarfile; tarfile.open(sys.argv[1]).extractall(sys.argv[2], filter="data")' "$f" "$M" && rm -f "$f";; esac
}
get asr-models/silero_vad.onnx 9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6 "$M/silero_vad.onnx"
get asr-models/sherpa-onnx-whisper-turbo.tar.bz2 b11acbbcd660b44a8e0df33724feb5aaa709cf65668f2823d59f656312544f22 "$M/sherpa-onnx-whisper-turbo"
get audio-tagging-models/sherpa-onnx-ced-small-audio-tagging-2024-04-19.tar.bz2 a3c9ef3e7f8dcf2720b148bb3c32a882a896a4abb00450a6c091772c54d11ef5 "$M/sherpa-onnx-ced-small-audio-tagging-2024-04-19"
get speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2 24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488 "$M/sherpa-onnx-pyannote-segmentation-3-0"
get speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498 "$M/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
if [ "$ok" = 1 ]; then touch "$H/ready-v1"; say "ready"; else say "usable, but some models are missing; they will be retried next time"; fi
exit 0
