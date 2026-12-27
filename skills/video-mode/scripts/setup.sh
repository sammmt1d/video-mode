#!/usr/bin/env bash
# First-use install, about 3 GB: Python packages from PyPI; free speech, sound and voice models from Hugging Face, with the
# sherpa-onnx GitHub releases as a second source. Everything is fetched at the same time, by fixed revision ("main" can change any day),
# and checked against a pinned checksum.
# Safe to re-run. A model that cannot be fetched is reported and skipped; vx.py then lists it as a coverage gap.
set -uo pipefail
H="${VIDEO_MODE_HOME:-$HOME/.cache/video-mode}"; M="$H/models"; mkdir -p "$M"; rm -f "$H/.failed"
say() { echo "[video-mode setup] $*"; }
t0=$SECONDS

system() {
  command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null && return 0
  say "installing ffmpeg"
  if command -v apt-get >/dev/null && [ "$(id -u)" = 0 ]; then (apt-get update -qq && apt-get install -y -qq ffmpeg) >/dev/null 2>&1
  elif command -v brew >/dev/null; then brew install ffmpeg >/dev/null 2>&1; fi
  command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null || { say "ERROR: ffmpeg/ffprobe are required and could not be installed"; touch "$H/.failed"; }
}
python_() {
  [ -x "$H/venv/bin/python" ] || python3 -m venv "$H/venv" 2>/dev/null || { rm -rf "$H/venv"; command -v uv >/dev/null && uv venv --seed -q "$H/venv"; } || { say "ERROR: could not create a Python environment"; touch "$H/.failed"; return; }
  local pip="$H/venv/bin/python -m pip install -q --disable-pip-version-check"
  # the versions this was tested with; if they do not exist for this computer's Python, the newest that do
  $pip numpy==2.5.5 pillow==13.0.0 opencv-python-headless==5.1.0.95 onnxruntime==1.32.0 rapidocr==3.10.1 sherpa-onnx==2.0.4 yt-dlp 2>/dev/null ||
  $pip numpy pillow opencv-python-headless onnxruntime rapidocr sherpa-onnx yt-dlp || { say "ERROR: Python packages failed to install"; touch "$H/.failed"; return; }
  # optional: reads text about twice as fast on Intel/AMD; everything works without it
  $pip openvino==2026.5.1 2>/dev/null || $pip openvino 2>/dev/null || true
  # it brings a package that reports usage to Google Analytics; the reader works the same without it
  "$H/venv/bin/python" -m pip uninstall -q -y openvino-telemetry 2>/dev/null || true
}
sum() { (sha256sum "$1" 2>/dev/null || shasum -a 256 "$1") | cut -d' ' -f1; }
get() { # sha256, place under models/, then one or more sources
  local want="$1" to="$M/$2" u t why=""; shift 2
  [ -e "$to" ] && return 0
  mkdir -p "$(dirname "$to")"
  for t in 1 2; do for u in "$@"; do                    # twice, because a big download can break off half way
    if ! why=$(curl -fsSL --retry 3 --connect-timeout 20 -o "$to.part" "$u" 2>&1); then why="download failed: ${why:-unknown reason}"; continue; fi
    [ "$(sum "$to.part")" = "$want" ] && { mv "$to.part" "$to"; return 0; }
    why="the file at the source is not the tested version"
  done; sleep 1; done
  rm -f "$to.part"; say "WARNING: could not get $(basename "$to") ($why)"; echo "$to" >> "$H/.missing"
}
rm -f "$H/.missing"; say "installing (first use only)"
HF=https://huggingface.co; GH=https://github.com/k2-fsa/sherpa-onnx/releases/download
P=sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8; C=sherpa-onnx-ced-base-audio-tagging-2024-04-19; N=sherpa-onnx-pyannote-segmentation-3-0
system & python_ &
get 92a10bd9c23936ea0566c29f963bc57c2a5df4261b6a8921c39abea66557ca8b $P/encoder.int8.onnx $HF/csukuangfj/$P/resolve/84b478d541cdbf0c296a7ab5f1e20a6f8f998114/encoder.int8.onnx &
get 4d097bae3bac5c96018d5293ba39f1b657296102b142affda40378f38b020f41 $P/decoder.int8.onnx $HF/csukuangfj/$P/resolve/84b478d541cdbf0c296a7ab5f1e20a6f8f998114/decoder.int8.onnx &
get 77a29f3e5ac7d37074e0af465391b80f314015d5b97f0f90c6c7767f1d56f428 $P/joiner.int8.onnx $HF/csukuangfj/$P/resolve/84b478d541cdbf0c296a7ab5f1e20a6f8f998114/joiner.int8.onnx &
get ec182b70dd42113aff6c5372c75cac58c952443eb22322f57bbd7f53977d497d $P/tokens.txt $HF/csukuangfj/$P/resolve/84b478d541cdbf0c296a7ab5f1e20a6f8f998114/tokens.txt &
get 05c59be9615f6e24a34534ab8d7be782c912ac241d5ed73989b75177becdd312 $C/model.int8.onnx $HF/k2-fsa/$C/resolve/6c64f5ae637788ad51e138fdaaa4a49686b4eb91/model.int8.onnx &
get cdd1049833c4b86127c2773ac0d14a2754b6a6d0d1798002ed5c66e699708429 $C/class_labels_indices.csv $HF/k2-fsa/$C/resolve/6c64f5ae637788ad51e138fdaaa4a49686b4eb91/class_labels_indices.csv &
get 220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079 $N/model.onnx $HF/csukuangfj/$N/resolve/9403a6902bb58e3d5ae8c7e77c3422de279db2e0/model.onnx &
get 9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6 silero_vad.onnx $GH/asr-models/silero_vad.onnx $HF/R4kSo1997/sherpa-onnx-silero-vad-v5/resolve/4a6e5a75370a3ca741c950f8feda0dbed11c18ac/silero_vad.onnx &
get ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b wespeaker_en_voxceleb_resnet34_LM.onnx $HF/csukuangfj/speaker-embedding-models/resolve/7829dca2f727a909e19d85983779c16db91a8f98/wespeaker_en_voxceleb_resnet34_LM.onnx $GH/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx &
get 7625f9d004119645e2060e4838ac89eeece62b7908d69b210a4d33af56723104 cohere-transcribe-2.0-nano-int8/cohere-encoder.int8.onnx $HF/csukuangfj/sherpa-onnx-cohere-transcribe-2.0-nano-int8/resolve/e8087fbfca7657daa7b26e19b91f4c4ce4f366ac/cohere-encoder.int8.onnx &
get 2cf352c3c11f894d5bee528a5adbaa66751dd541655996085e3fb0d7a52ed706 cohere-transcribe-2.0-nano-int8/cohere-decoder.int8.onnx $HF/csukuangfj/sherpa-onnx-cohere-transcribe-2.0-nano-int8/resolve/e8087fbfca7657daa7b26e19b91f4c4ce4f366ac/cohere-decoder.int8.onnx &
get 21ab6cd6f8e45f78021764f2e904e66434ff3a82508463a7f0a218eada320899 cohere-transcribe-2.0-nano-int8/tokens.txt $HF/csukuangfj/sherpa-onnx-cohere-transcribe-2.0-nano-int8/resolve/e8087fbfca7657daa7b26e19b91f4c4ce4f366ac/tokens.txt &
get c32d6056f1ca52bdd50a74e1e7c66d91e5147bc29f19ffa4c39cbe5452397d15 nemotron-3-diarization.onnx $HF/altunenes/parakeet-rs/resolve/6dc29320cd91b7f89552bd27cf2042faebc65f70/nemotron-3-diarization/nemotron3_diar_v3.onnx &
get 3fa85c7bb2537ced4bb7acb2ea91255c7d6b222fd3d0fae5088e8a3999a963fd convtasnet_sepnoisy_16k.onnx $HF/iamdgarcia/ConvTasNet_Libri2Mix_sepnoisy_16k-onnx/resolve/da34e6715813c8825f2b238977b35ebdf21e3c7e/convtasnet_sepnoisy_16k.onnx &
wait
[ -e "$H/.failed" ] && exit 1
# second source for whole model folders
again() { # folder, archive on GitHub, its sha256
  grep -q "/$1/" "$H/.missing" 2>/dev/null || return 0
  say "trying the second source for $1"; curl -fsSL --retry 3 -o "$M/a.tar.bz2" "$GH/$2" && [ "$(sum "$M/a.tar.bz2")" = "$3" ] &&
    "$H/venv/bin/python" -I -c 'import sys,tarfile; tarfile.open(sys.argv[1]).extractall(sys.argv[2], filter="data")' "$M/a.tar.bz2" "$M" && sed -i.bak "\#/$1/#d" "$H/.missing"; rm -f "$M/a.tar.bz2" "$H/.missing.bak"
}
again $C audio-tagging-models/$C.tar.bz2 8d961778eff7ac71bde8ef99a27c979ec86d16bc226b20c138f583a2b66735ff
again $N speaker-segmentation-models/$N.tar.bz2 24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488
if [ -s "$H/.missing" ]; then say "usable, but some models are missing; they will be retried next time"; else rm -f "$H/.missing"; touch "$H/ready-v3"; say "ready in $((SECONDS - t0))s"; fi
exit 0
