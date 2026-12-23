"""One 5-second clip with known answers, saved the way phones, apps and websites save video; the tool must find the same things in each.
formats.py [name ...]    results: work/fmt/<name>.vx"""
import json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
B = Path(__file__).resolve().parent; C = B / "work/clips"; O = B / "work/fmt"; O.mkdir(parents=True, exist_ok=True); SRC = "mix5_1"
X264 = "-c:v libx264 -preset veryfast -crf 18 -pix_fmt yuv420p"
V = dict(  # name: (extension, frame-rate factor, ffmpeg options before -i, after -i)
    hevc4k=("mp4", 1, "", "-vf scale=2160:3840:flags=lanczos -c:v libx265 -preset ultrafast -crf 20 -tag:v hvc1 -c:a copy"),
    fps120=("mp4", 4, "", f"-vf fps=120 {X264} -c:a copy"),
    fps60=("mov", 2, "", f"-vf fps=60 {X264} -c:a pcm_s16le"),
    av1=("webm", 1, "", "-c:v libsvtav1 -preset 10 -crf 28 -c:a libopus -b:a 64k"),
    vp9=("webm", 1, "", "-c:v libvpx-vp9 -deadline realtime -cpu-used 8 -crf 28 -b:v 0 -c:a libopus -b:a 48k"),
    rotated=("mp4", 1, "", f"-vf transpose=2 {X264} -c:a copy"),       # stored sideways with a rotation tag, as phones do; the tag is added below
    vfr=("mp4", 1, "", f"-vf select='not(eq(mod(n\\,7)\\,3))' -fps_mode vfr {X264} -c:a copy"),
    hdr=("mp4", 1, "", "-vf setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv,zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt2020:t=smpte2084:m=bt2020nc:r=tv,format=yuv420p10le -c:v libx265 -preset ultrafast -crf 18 -x265-params colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc -color_primaries bt2020 -color_trc smpte2084 -colorspace bt2020nc -tag:v hvc1 -c:a copy"),
    silent=("mp4", 1, "", f"{X264} -an"),
    low=("mp4", 1, "", "-vf scale=360:640 -c:v libx264 -preset veryfast -crf 30 -pix_fmt yuv420p -c:a aac -b:a 32k -ar 22050"),
    mkv51=("mkv", 1, "", f"{X264} -c:a ac3 -ac 6"),
    late=("mp4", 1, "", f"{X264} -c:a copy -output_ts_offset 1.4"),
    avi=("avi", 1, "", "-c:v mpeg4 -q:v 2 -c:a libmp3lame"),
    soundonly=("m4a", 1, "", "-vn -c:a copy"),
    second=("mp4", 1, "", f"-t 1 {X264} -c:a aac"))
def make(n):
    ext, k, pre, post = V[n]; out = C / f"fmt_{n}.{ext}"; r = subprocess.run(["ffmpeg", "-y", "-v", "error", *pre.split(), "-i", str(C / f"{SRC}.mp4"), *post.split(), str(out)], capture_output=True, text=True)
    if r.returncode: return f"{n}: cannot be made here ({r.stderr.strip()[-120:]})"
    if n == "rotated":
        t = out.with_name("tmp_rot.mp4"); subprocess.run(["ffmpeg", "-y", "-v", "error", "-display_rotation", "-90", "-i", str(out), "-c", "copy", str(t)], check=True); t.rename(out)
    T = json.loads((C / f"{SRC}.json").read_text()); T["fps"] *= k; T["file"] = out.name
    for e in T["events"]: e["a"] *= k; e["b"] = (e["b"] + 1) * k - 1
    if "cuts" in T: T["cuts"] = [c * k for c in T["cuts"]]
    if n == "second": T["events"] = [e for e in T["events"] if e["a"] < T["fps"] - 2]; T["speech"] = []; T["sounds"] = []
    if n == "vfr":                                      # frames were dropped, so match on time instead of frame number
        keep = [i for i in range(10000) if i % 7 != 3]
        for e in T["events"]: e["a"], e["b"] = sum(q < e["a"] for q in keep[:e["a"] + 1]), max(0, sum(q <= e["b"] for q in keep[:e["b"] + 2]) - 1)
    (C / f"fmt_{n}.json").write_text(json.dumps(T)); return None
def run(n):
    f = next(p for p in C.glob(f"fmt_{n}.*") if p.suffix != ".json"); d = O / f"fmt_{n}.vx"; subprocess.run(["rm", "-rf", str(d)]); t = time.time()
    r = subprocess.run(["bash", str(B.parent / "skills/video-mode/scripts/vx"), "run", str(f), "-o", str(d)], capture_output=True, text=True); return n, r.returncode, time.time() - t, (r.stderr + r.stdout)[-600:]
if __name__ == "__main__":
    names = sys.argv[1:] or list(V)
    with ThreadPoolExecutor(4) as p: bad = [b for b in p.map(make, names) if b]
    print(*bad, sep="\n"); names = [n for n in names if not any(b.startswith(n + ":") for b in bad)]
    with ThreadPoolExecutor(2) as p:
        for n, code, sec, tail in p.map(run, names): print(f"{n:10} {'ok' if not code else 'FAILED'} {sec:.0f}s", "" if not code else tail, flush=True)
