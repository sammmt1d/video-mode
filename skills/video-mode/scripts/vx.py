"""video-mode: full-coverage video analysis.

Every decoded frame gets a row in frames.csv and every second of audio is swept, so whatever is
not represented in the output is listed in COVERAGE.md instead of being dropped silently.
"""
import argparse, csv, difflib, hashlib, json, math, os, re, shutil, subprocess, sys, time
from multiprocessing import get_context
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HOME = Path(os.environ.get("VIDEO_MODE_HOME", Path.home() / ".cache/video-mode"))
MODELS = HOME / "models"
RATES = [12, 8, 4, 2, 1, 0.5, 0.25]      # candidate sampling rates for continuous motion (frames/s)
T_MEAN, T_BLOCK = 4.0, 12.0        # "looks different" thresholds, 0-255 scale
RECENT = 6                         # how many earlier kept frames a frame may match (blinks, flashes)
SR = 16000


# ---------- helpers ----------
def log(*a): print("[vx]", *a, file=sys.stderr, flush=True)

def die(msg): sys.exit(f"[vx] ERROR: {msg}")

def tc(t, sep="."):
    ms = int(round(max(t, 0) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{sep}{ms % 1000:03d}"

def parse_t(s):
    sec = 0.0
    for p in str(s).split(":"): sec = sec * 60 + float(p)
    return sec

def run(cmd, **k): return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, errors="replace", **k)

def jload(p, default=None):
    p = Path(p)
    return json.loads(p.read_text()) if p.exists() else default

def jsave(p, o): Path(p).write_text(json.dumps(o, indent=1, ensure_ascii=False))

def ffver():
    m = re.search(r"version n?(\d+)\.(\d+)", run(["ffmpeg", "-version"]).stdout)
    return (int(m[1]), int(m[2])) if m else (99, 0)

def passthrough(): return ["-fps_mode", "passthrough"] if ffver() >= (5, 1) else ["-vsync", "passthrough"]


class Job:
    def __init__(self, out):
        self.dir = Path(out)
        self.info = jload(self.dir / "source.json")
        if not self.info: die(f"{out} is not a video-mode folder (no source.json)")
        self.src = self.info["path"]

    def p(self, *a): return self.dir.joinpath(*a)
    @property
    def video(self): return self.info.get("video")
    @property
    def duration(self): return self.info["duration"]

    def frames(self):
        with open(self.p("frames.csv")) as f:
            return [dict(n=int(r["frame"]), t=float(r["time"]), hash=r["hash"], cut=r["cut"] == "1", rep=int(r["represented_by"]),
                         over=r["motion_sampled"] == "1", d=float(r["difference"])) for r in csv.DictReader(f)]

    def vf_display(self):
        """Filters that turn a decoded frame into what a normal screen shows (HDR is tone-mapped)."""
        if self.video and self.video.get("hdr"):
            return ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
                    "zscale=t=bt709:m=bt709:r=tv,format=yuv444p")
        return ""


# ---------- stage: probe ----------
def probe(src, out):
    r = run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-show_chapters", "-count_packets", "-of", "json", src])
    if r.returncode: die(f"ffprobe cannot read this file: {r.stderr.strip()[:400]}")
    d = json.loads(r.stdout)
    h = hashlib.sha256()
    with open(src, "rb") as f:
        while b := f.read(1 << 22): h.update(b)
    S = d.get("streams", [])
    pic = lambda s: s.get("disposition", {}).get("attached_pic")
    vids = [s for s in S if s["codec_type"] == "video" and not pic(s)]
    dur = float(d["format"].get("duration") or 0) or max([float(s.get("duration") or 0) for s in S] or [0])
    info = dict(path=str(Path(src).resolve()), sha256=h.hexdigest(), bytes=os.path.getsize(src), duration=dur,
                container=d["format"].get("format_long_name"), tags=d["format"].get("tags", {}), chapters=d.get("chapters", []), streams=S,
                audio=[s["index"] for s in S if s["codec_type"] == "audio"],
                subs=[s["index"] for s in S if s["codec_type"] == "subtitle"],
                other=[s["index"] for s in S if s["codec_type"] in ("data", "attachment")],
                pics=[s["index"] for s in S if s["codec_type"] == "video" and pic(s)],
                extra_video=[s["index"] for s in vids[1:]])
    if vids:
        v = vids[0]
        rot = next((int(x["rotation"]) for x in v.get("side_data_list", []) if "rotation" in x), 0)
        w, hh = v["width"], v["height"]
        if rot % 180: w, hh = hh, w
        info["video"] = dict(index=v["index"], width=w, height=hh, codec=v["codec_name"], pix_fmt=v.get("pix_fmt"), rotation=rot,
                             fps=v.get("avg_frame_rate"), packets=int(v.get("nb_read_packets") or 0),
                             hdr=v.get("color_transfer") in ("smpte2084", "arib-std-b67"),
                             interlaced=v.get("field_order", "progressive") not in ("progressive", "unknown"),
                             captions=bool(v.get("closed_captions")))
    if not vids and not info["audio"]: die("no video or audio streams in this file")
    jsave(out / "source.json", info)
    log(f"{Path(src).name}: {tc(dur)}, " + (f"{info['video']['width']}x{info['video']['height']} {info['video']['codec']}, " if vids else "no video, ") +
        f"{len(info['audio'])} audio, {len(info['subs'])} subtitle, {len(info['other'])} other stream(s)")


# ---------- stage: frames ----------
class Selector:
    """Keeps a frame when it looks different from what is already kept, at most `rate` per second while
    things move. Cuts and single-frame flashes are always kept, whatever the rate."""
    def __init__(self, rate):
        self.rate, self.kept, self.sigs, self.rows, self.cur = rate, [], {}, [], -1

    def _keep(self, n, t, sig):
        self.kept.append(n); self.sigs[n] = sig; self.cur = n; self.t = t
        if len(self.kept) > RECENT: self.sigs.pop(self.kept[-RECENT - 1], None)

    def step(self, n, t, sig, cut, prev, memo):
        def cmp(k):
            if k not in memo: memo[k] = differs(sig, self.sigs[k])
            return memo[k]
        if self.cur < 0:
            self._keep(n, t, sig); self.rows.append((n, 0.0, 0)); return
        if self.cur not in self.sigs: self.cur = self.kept[-1]
        ch, d = cmp(self.cur)
        due = cut or t - self.t >= 1 / self.rate - 1e-4
        if ch and due:                                # back to an earlier look (blink, flash, A/B)? then nothing new
            for k in reversed(self.kept[-RECENT:]):
                if k != self.cur:
                    c2, d2 = cmp(k)
                    if not c2: self.cur, ch, d = k, False, d2; break
        if ch and cut and prev is not None and self.rows[-1][2] and self.kept[-1] != n - 1:
            keep_cur = self.cur                       # end state of the shot that just finished
            self._keep(n - 1, prev[0], prev[1]); self.rows[-1] = (n - 1, 0.0, 0); self.cur = keep_cur
        if ch and due:
            self._keep(n, t, sig); self.rows.append((n, 0.0, 0)); return
        self.rows.append((self.cur, d, int(ch)))


def signature(img):
    return img, cv2.resize(img, (16, 16), interpolation=cv2.INTER_AREA).astype(np.int16)

def differs(a, b):
    """Is there a visible change anywhere? Returns (yes/no, strength relative to the threshold)."""
    coarse = float(np.abs(a[1] - b[1]).max(axis=2).mean())
    if coarse > T_MEAN + 1: return True, coarse / T_MEAN      # the full comparison can only come out higher
    a, b = a[0], b[0]
    bl = cv2.resize(cv2.absdiff(a, b), (a.shape[1] // 5, a.shape[0] // 5), interpolation=cv2.INTER_AREA).max(axis=2)
    mean, noise = float(cv2.mean(bl)[0]), float(np.median(bl))
    peak = float(bl.max()) - 3 * noise            # grain raises every block, a real change only some
    return (mean > T_MEAN or peak > T_BLOCK), max(mean / T_MEAN, peak / T_BLOCK)


def stage_frames(job, a):
    v = job.video
    if not v: return
    sc = min(1.0, 640 / max(v["width"], v["height"]))       # fine enough to notice one small digit changing
    W, H = max(40, round(v["width"] * sc / 5) * 5), max(40, round(v["height"] * sc / 5) * 5)
    disp = job.vf_display()
    md5f = job.p("frames.hash")
    cmd = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", job.src,
           "-map", f"0:{v['index']}", *passthrough(), "-enc_time_base", "-1", "-f", "framehash", "-hash", "murmur3", md5f,
           "-map", f"0:{v['index']}", *passthrough(), "-vf", (disp + "," if disp else "") + f"scale={W}:{H}:flags=area", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    errf = open(job.p("decode_errors.log"), "w")
    pr = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=errf)
    # Timestamps come from the hash file, which is only complete at the end, so estimate for the rate limit.
    num, den = (int(x) for x in (v["fps"] or "30/1").split("/"))
    fps = num / den if num and den else 30.0
    rates = [1e9] if a.every_frame else [a.motion_fps] if a.motion_fps else RATES
    sels, cap = [Selector(r) for r in rates], budget(job, a) * PER_SHEET
    if a.every_frame: globals()["T_MEAN"], globals()["T_BLOCK"] = 0.0, 0.0
    prev, hist, cuts, n, size, t0 = None, [], [], 0, W * H * 3, time.time()
    while True:
        buf = pr.stdout.read(size)
        if len(buf) < size: break
        sig = signature(np.frombuffer(buf, np.uint8).reshape(H, W, 3))
        t = n / fps
        cut = False
        if prev is not None:
            step = cv2.norm(sig[0], prev[1][0], cv2.NORM_L1) / size
            med = sorted(hist)[len(hist) // 2] if hist else 0.0
            cut = step > max(10.0, 4 * med)
            hist = (hist + [step])[-12:]
        cuts.append(cut)
        memo = {}
        for s in sels: s.step(n, t, sig, cut, prev, memo)
        while len(sels) > 1 and len(sels[0].kept) > cap: sels.pop(0)
        prev = (t, sig); n += 1
        if n % 3000 == 0: log(f"  scanned {n} frames ({tc(t)})")
    pr.wait(); errf.close()
    if not n: die("no video frames could be decoded; see decode_errors.log")
    tb, meta = 1.0, []
    for line in open(md5f):
        if line.startswith("#tb 0:"):
            x, y = line.split(":")[1].split("/"); tb = int(x) / int(y)
        elif not line.startswith("#"):
            c = [x.strip() for x in line.split(",")]; meta.append((int(c[2]) * tb, int(c[3]) * tb, c[5]))
    if len(meta) != n: die(f"internal mismatch: {len(meta)} hashed frames but {n} compared")
    sel = sels[0]
    kept = sorted(set(sel.kept))
    with open(job.p("frames.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow("frame time hash cut represented_by difference motion_sampled".split())
        for i, ((t, _, h), (rep, d, over)) in enumerate(zip(meta, sel.rows)):
            w.writerow([i, f"{t:.6f}", h, int(cuts[i]), rep, f"{d:.3f}", over])
    md5f.unlink()
    end = meta[-1][0] + (meta[-1][1] or 1 / fps)
    jsave(job.p("frames.json"), dict(decoded=n, packets=v["packets"], unique=len({m[2] for m in meta}), kept=len(kept), motion_fps=None if a.every_frame else sel.rate,
                                     motion_sampled=sum(r[2] for r in sel.rows), cuts=sum(cuts), end=end, every_frame=a.every_frame,
                                     decode_errors=sum(1 for _ in open(job.p("decode_errors.log")))))
    log(f"  {n} frames decoded in {time.time() - t0:.0f}s; {len(kept)} kept, {sum(cuts)} cuts, motion sampled at {'every frame' if a.every_frame else str(sel.rate) + '/s'}")
    shutil.rmtree(job.p("keep"), ignore_errors=True); job.p("keep").mkdir()
    extract(job, kept, job.p("keep"), "jpg")


PER_SHEET = 20

def budget(job, a):
    """Contact sheets to aim for: 8 for a short clip, rising to 60 for an hour. Cuts are kept even beyond it."""
    return a.sheets or min(60, round(8 + 2 * job.duration / 60))

def tree(ns):
    if len(ns) == 1: return f"eq(n,{ns[0]})"
    m = len(ns) // 2
    return f"({tree(ns[:m])}+{tree(ns[m:])})"


def extract(job, ns, folder, ext, vf_extra=""):
    """Write exactly the frames numbered `ns`, full resolution, named by frame number."""
    ns = sorted(ns); disp = job.vf_display()
    for c in range(0, len(ns), 4000):
        part, tmp = ns[c:c + 4000], folder / f"tmp{c}"
        tmp.mkdir()
        vf = f"select='{tree(part)}'" + (f",{disp}" if disp else "") + (f",{vf_extra}" if vf_extra else "")
        q = ["-q:v", "1", "-qmin", "1", "-pix_fmt", "yuvj444p"] if ext == "jpg" else ["-pix_fmt", "rgb24"]
        r = run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", job.src, "-map", f"0:{job.video['index']}", "-vf", vf, *passthrough(),
                 *q, "-frames:v", len(part), tmp / f"%07d.{ext}"])
        got = sorted(tmp.iterdir())
        if len(got) != len(part): die(f"extracted {len(got)} of {len(part)} frames: {r.stderr[-300:]}")
        for n, g in zip(part, got): g.rename(folder / f"f{n:07d}.{ext}")
        tmp.rmdir()


# ---------- stage: sheets ----------
def font(sz):
    try: return ImageFont.load_default(size=sz)
    except TypeError: return ImageFont.load_default()

def grid(p, aspect, W=1960, H=1500, bar=24):
    best = None
    for cols in range(1, p + 1):
        rows = math.ceil(p / cols)
        w = min((W - 6 * (cols + 1)) / cols, ((H - 6 * (rows + 1)) / rows - bar) * aspect)
        if best is None or w > best[0]: best = (w, cols, rows)
    return int(best[0]), best[1], best[2]

def draw_sheet(items, cols, w, h, path, bar=24):
    """items: (image path or PIL image, label, highlight)"""
    rows = math.ceil(len(items) / cols)
    im = Image.new("RGB", (cols * (w + 6) + 6, rows * (h + bar + 6) + 6), (24, 24, 24))
    d, f = ImageDraw.Draw(im), font(max(12, min(17, w // 20)))
    for i, (src, label, hot) in enumerate(items):
        x, y = 6 + i % cols * (w + 6), 6 + i // cols * (h + bar + 6)
        t = (Image.open(src) if not isinstance(src, Image.Image) else src).convert("RGB").resize((w, h), Image.LANCZOS)
        im.paste(t, (x, y + bar)); d.text((x + 3, y + 3), label, fill=(255, 205, 80) if hot else (235, 235, 235), font=f)
    im.save(path, quality=90)

def stage_sheets(job, a):
    if not job.video: return
    fr = job.frames(); fi = jload(job.p("frames.json"))
    kept = sorted({f["rep"] for f in fr} | {int(p.stem[1:]) for p in job.p("keep").iterdir()})
    p = next((p for p in (8, 10, 12, 15) if len(kept) / p <= budget(job, a) / 2), PER_SHEET)
    asp = job.video["width"] / job.video["height"]
    w, cols, _ = grid(min(p, len(kept)), asp); w = min(w, max(job.video["width"], 480)); h = max(1, round(w / asp))
    shutil.rmtree(job.p("sheets"), ignore_errors=True); job.p("sheets").mkdir()
    index, shot, shot_of = [], 1, {}
    for f in fr:
        if f["cut"]: shot += 1
        shot_of[f["n"]] = shot
    for s in range(0, len(kept), p):
        part, name, items = kept[s:s + p], f"sheet_{s // p + 1:03d}", []
        for n in part:
            nxt = kept[kept.index(n) + 1] if n != kept[-1] else None
            hold = (fr[nxt]["t"] if nxt is not None else fi["end"]) - fr[n]["t"]
            items.append((job.p("keep", f"f{n:07d}.jpg"), f"{tc(fr[n]['t'])} s{shot_of[n]}" + (" CUT" if fr[n]["cut"] else "") + (f" +{hold:.1f}s" if hold >= 1.5 else ""), fr[n]["cut"]))
        draw_sheet(items, cols, w, h, job.p("sheets", name + ".jpg"))
        end = fr[kept[s + p]]["t"] if s + p < len(kept) else fi["end"]
        index.append(dict(sheet=name, start=fr[part[0]]["t"], end=end, frames=part))
    jsave(job.p("sheets.json"), index)
    if job.p("review.json").exists(): job.p("review.json").unlink()     # notes belong to the sheets they were made from
    log(f"  {len(index)} contact sheet(s), {p} frames each, {w}x{h} per frame")


# ---------- stage: embedded streams ----------
def stage_embedded(job, a):
    d = job.p("embedded"); shutil.rmtree(d, ignore_errors=True); d.mkdir()
    res = dict(subs=[], other=[], pics=[])
    by = {s["index"]: s for s in job.info["streams"]}
    def ff(*c): return run(["ffmpeg", "-nostdin", "-y", "-v", "error", *c])
    for i in job.info["subs"]:
        s = by[i]; o = d / f"subtitles_{i}.srt"
        good = ff("-i", job.src, "-map", f"0:{i}", o).returncode == 0 and o.exists()
        if not good: o.unlink(missing_ok=True)
        res["subs"].append(dict(stream=i, codec=s.get("codec_name"), language=s.get("tags", {}).get("language"), file=o.name if good else None))
    if job.video and job.video["captions"]:
        (d / "in").symlink_to(job.src); o = d / "closed_captions.srt"
        run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i", "movie=in[out0+subcc]", "-map", "0:s", o.name], cwd=d); (d / "in").unlink()
        good = o.exists() and o.stat().st_size > 0
        res["subs"].append(dict(stream="closed captions", codec="eia_608", language=None, file=o.name if good else None))
    for i in job.info["pics"]:
        o = d / f"cover_{i}.png"; ff("-i", job.src, "-map", f"0:{i}", "-frames:v", "1", o)
        res["pics"].append(dict(stream=i, file=o.name if o.exists() else None))
    for i in job.info["other"]:
        o = d / f"data_{i}.bin"; ff("-i", job.src, "-map", f"0:{i}", "-c", "copy", "-f", "data", o)
        s = by[i]
        res["other"].append(dict(stream=i, kind=s["codec_type"], codec=s.get("codec_name") or s.get("codec_tag_string"), tags=s.get("tags", {}), file=o.name if o.exists() and o.stat().st_size else None))
    jsave(job.p("embedded.json"), res)

def read_srt(p):
    out = []
    for blk in re.split(r"\n\s*\n", Path(p).read_text(errors="replace").replace("\r", "")):
        m = re.search(r"((?:\d+:)?\d+:\d+)[,.](\d+)\s*-->\s*((?:\d+:)?\d+:\d+)[,.](\d+)[^\n]*\n(.*)", blk, re.S)
        if m: out.append((parse_t(f"{m[1]}.{m[2]}"), parse_t(f"{m[3]}.{m[4]}"), re.sub(r"<[^>]+>|\{\\[^}]*\}", "", m[5]).strip()))
    return out


# ---------- stage: audio ----------
def load_pcm(job, idx, start=0.0, end=None, ch=None):
    """16 kHz float samples aligned to the video clock (late starts and gaps become silence)."""
    c = ["ffmpeg", "-nostdin", "-v", "error", "-i", job.src, "-map", f"0:{idx}", "-af", f"aresample={SR}:async=1:first_pts=0"]
    if start or end: c += ["-ss", start] + (["-to", end] if end else [])
    n = ch or next(int(s.get("channels") or 1) for s in job.info["streams"] if s["index"] == idx)
    r = subprocess.run([str(x) for x in c + ["-ac", n, "-f", "f32le", "pipe:1"]], capture_output=True)
    x = np.frombuffer(r.stdout, np.float32); x = x[:len(x) // n * n].reshape(-1, n)
    return x, r.stderr.decode(errors="replace").strip()

def to_mono(x):
    m = x.mean(axis=1); rms = lambda y: float(np.sqrt(np.mean(y ** 2) + 1e-12))
    if x.shape[1] > 1 and rms(m) < 0.5 * max(rms(x[:, i]) for i in range(x.shape[1])):
        i = max(range(x.shape[1]), key=lambda i: rms(x[:, i]))
        return np.ascontiguousarray(x[:, i]), f"channels cancel when mixed; used channel {i + 1}"
    return np.ascontiguousarray(m), None

def threads(): return max(1, os.cpu_count() or 1)

def recognizer(lang=""):
    import sherpa_onnx as so
    d = MODELS / "sherpa-onnx-whisper-turbo"
    if not d.exists(): return None
    return so.OfflineRecognizer.from_whisper(str(d / "turbo-encoder.int8.onnx"), str(d / "turbo-decoder.int8.onnx"), str(d / "turbo-tokens.txt"),
                                             language=lang, num_threads=threads(), enable_segment_timestamps=True)

def transcribe(rec, x, s, e):
    """Text for samples between s and e seconds, as [(start, end, text)], plus the detected language."""
    pad = 0.2; a, b = max(0, int((s - pad) * SR)), min(len(x), int((e + pad) * SR))
    st = rec.create_stream(); st.set_option("max_tokens_per_second", "25"); st.accept_waveform(SR, np.concatenate([x[a:b], np.zeros(SR // 2, np.float32)])); rec.decode_stream(st)
    r = st.result; off = a / SR
    segs = [(off + t, off + t + d, x_.strip()) for t, d, x_ in zip(r.segment_timestamps, r.segment_durations, r.segment_texts)] if getattr(r, "segment_texts", None) else []
    segs = [(max(s - pad, p), min(e + pad, q), t) for p, q, t in segs if t]
    return (segs or ([(s, e, r.text.strip())] if r.text.strip() else [])), r.lang.strip("<|>")

def vad_segments(x):
    import sherpa_onnx as so
    c = so.VadModelConfig(); c.sample_rate = SR
    c.silero_vad = so.SileroVadModelConfig(model=str(MODELS / "silero_vad.onnx"), threshold=0.35, min_silence_duration=0.35, min_speech_duration=0.1, window_size=512, max_speech_duration=26)
    v = so.VoiceActivityDetector(c, buffer_size_in_seconds=60); out = []
    def drain():
        while not v.empty():
            out.append((v.front.start / SR, (v.front.start + len(v.front.samples)) / SR)); v.pop()
    for i in range(0, len(x), 512): v.accept_waveform(np.pad(x[i:i + 512], (0, max(0, 512 - len(x[i:i + 512]))))); drain()
    v.flush(); drain()
    m = []
    for s, e in out:            # join close neighbours so the recogniser has context
        if m and s - m[-1][1] < 1.0 and e - m[-1][0] <= 27: m[-1] = (m[-1][0], e)
        else: m.append((s, e))
    return m

def level(x):
    """Even out loudness second by second (at most +30 dB, and never lifting near-silence)."""
    n = len(x) // SR + 1; r = np.array([np.sqrt(np.mean(x[i * SR:(i + 1) * SR] ** 2)) if len(x[i * SR:(i + 1) * SR]) else 0 for i in range(n)])
    g = np.where(r > 1e-4, np.clip(0.07 / np.maximum(r, 1e-6), 1, 31), 1.0)
    return np.clip(x * np.interp(np.arange(len(x)) / SR, np.arange(n) + .5, g), -1, 1).astype(np.float32)

def tag_sounds(x, dur):
    import sherpa_onnx as so
    d = MODELS / "sherpa-onnx-ced-small-audio-tagging-2024-04-19"
    if not d.exists(): return None
    t = so.AudioTagging(so.AudioTaggingConfig(model=so.AudioTaggingModelConfig(ced=str(d / "model.int8.onnx"), num_threads=threads()), labels=str(d / "class_labels_indices.csv"), top_k=10))
    rows = []
    for k in range(max(1, math.ceil(dur - 1))):
        w = x[k * SR:(k + 2) * SR]
        if len(w) < SR // 4: break
        db = 20 * math.log10(float(np.sqrt(np.mean(w ** 2))) + 1e-9)
        if db < -75: rows.append((k, db, {})); continue
        s = t.create_stream(); s.accept_waveform(SR, np.pad(w, (0, 2 * SR - len(w))))
        rows.append((k, db, {e.name: round(float(e.prob), 3) for e in t.compute(s) if e.prob >= 0.1}))
    return rows

VOICE = {"Speech", "Male speech, man speaking", "Female speech, woman speaking", "Child speech, kid speaking", "Conversation", "Narration, monologue",
         "Singing", "Male singing", "Female singing", "Child singing", "Rapping", "Choir", "Whispering", "Shout", "Yell", "Chant", "Speech synthesizer", "Babbling"}

def voice_p(r): return max([p for n, p in r[2].items() if n in VOICE] or [0.0])

def diarize(x):
    import sherpa_onnx as so
    seg, emb = MODELS / "sherpa-onnx-pyannote-segmentation-3-0/model.onnx", MODELS / "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
    if not (seg.exists() and emb.exists()): return None
    c = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(seg)), num_threads=threads()),
        embedding=so.SpeakerEmbeddingExtractorConfig(model=str(emb), num_threads=threads()),
        clustering=so.FastClusteringConfig(num_clusters=-1, threshold=0.6))
    order, out = {}, []
    for r in so.OfflineSpeakerDiarization(c).process(x).sort_by_start_time():
        out.append((r.start, r.end, order.setdefault(r.speaker, f"S{len(order) + 1}")))
    return out

def spans(rows, thr=0.3):
    """Merge per-second tags into [start, end, label, peak] events."""
    done, live = [], {}
    for k, _, tags in rows:
        for n, p in tags.items():
            if p < thr: continue
            if n in live and k <= live[n][1]: live[n][1] = k + 2; live[n][3] = max(live[n][3], p)
            else:
                if n in live: done.append(live[n])
                live[n] = [k, k + 2, n, p]
    return sorted(done + list(live.values()))

def stage_audio(job, a):
    shutil.rmtree(job.p("audio"), ignore_errors=True); job.p("audio").mkdir()
    tracks, rec = [], None
    for num, idx in enumerate(job.info["audio"], 1):
        t0 = time.time(); T = dict(track=num, stream=idx, problems=[]); st = next(s for s in job.info["streams"] if s["index"] == idx)
        T["language_tag"] = st.get("tags", {}).get("language")
        r = run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", job.src, "-map", f"0:{idx}", "-c:a", "flac", job.p("audio", f"track{num}.flac")])
        if r.returncode: T["problems"].append("lossless copy failed: " + r.stderr.strip()[-200:])
        x, err = load_pcm(job, idx)
        if err: T["problems"].append(f"{len(err.splitlines())} decode warning(s), first: {err.splitlines()[0][:160]}")
        x, note = to_mono(x)
        if note: T["note"] = note
        dur = T["decoded_seconds"] = len(x) / SR
        T["expected_seconds"] = float(st.get("duration") or job.duration)
        rms = 20 * math.log10(float(np.sqrt(np.mean(x ** 2))) + 1e-9) if len(x) else -180
        T["level_db"] = round(rms, 1)
        T.update(speech=[], sounds=[], speakers=0)
        if rms < -80: T["silent"] = True; tracks.append(T); log(f"  track {num}: digital silence"); continue
        gain = min(20.0, 0.1 / (10 ** (rms / 20))) if rms < -35 else 1.0     # very quiet tracks are lifted for the models only
        x = np.clip(x * gain, -1, 1).astype(np.float32)
        rows = tag_sounds(x, dur)
        if rows is None: T["problems"].append("sound tagging model missing")
        else:
            T["sounds"] = [dict(start=s, end=min(e, dur), label=n, peak=p) for s, e, n, p in spans(rows)]
            T["level_curve_db"] = [round(r[1] - 20 * math.log10(gain), 1) for r in rows]
        if rec is None: rec = recognizer(a.lang or "")
        if rec is None or not (MODELS / "silero_vad.onnx").exists(): T["problems"].append("speech model missing: speech was NOT transcribed")
        else:
            seg = [(s, e, "") for s, e in vad_segments(x)]
            # Second pass with quiet stretches lifted, so whispers and background voices are not skipped.
            free = lambda s, e: sum(max(0, min(e, q) - max(s, p)) for p, q, _ in seg) < 0.2 * (e - s)
            seg += [(s, e, "") for s, e in vad_segments(level(x)) if free(s, e)]
            # Anything the tagger hears as a voice but the detector skipped is transcribed too, and marked.
            for r in rows or []:
                if voice_p(r) >= 0.4:
                    s, e = r[0], min(r[0] + 2, dur)
                    if sum(max(0, min(e, q) - max(s, p)) for p, q, _ in seg) < 0.2:
                        if seg and seg[-1][2] == "rescued" and s <= seg[-1][1] and e - seg[-1][0] <= 24: seg[-1] = (seg[-1][0], e, "rescued")
                        else: seg.append((s, e, "rescued"))
            who = diarize(x)
            if who is None: T["problems"].append("speaker model missing")
            for i, (s, e, kind) in enumerate(sorted(seg)):
                if i and i % 100 == 0: log(f"  transcribed to {tc(s)}")
                lines, lang = transcribe(rec, x, s, e)
                heard = max([voice_p(r) for r in rows or [] if r[0] < e and r[0] + 2 > s] or [0 if rows else 1])
                if not lines and heard >= 0.4: T["speech"].append(dict(start=s, end=e, text="[voice heard, words not recognised]", speaker=None, lang=None, uncertain=True, unlikely=False))
                for p, q, text in lines:
                    if re.fullmatch(r"\s*([*(\[♪].*[*)\]♪]|[^\w]*)\s*", text): T.setdefault("sound_captions", []).append(dict(start=round(p, 2), end=round(q, 2), text=text)); continue
                    ov = {}
                    for ds, de, sp in who or []: ov[sp] = ov.get(sp, 0) + max(0, min(q, de) - max(p, ds))
                    sp = max(ov, key=ov.get) if ov and max(ov.values()) > 0 else None
                    words = text.lower().split(); loop = len(words) > 12 and len(set(words)) / len(words) < 0.3
                    T["speech"].append(dict(start=round(p, 3), end=round(q, 3), text=text, speaker=sp, lang=lang, uncertain=bool(kind or loop or heard < 0.2), unlikely=heard < 0.2))
            T["speakers"] = len({s["speaker"] for s in T["speech"]} - {None})
        n = job.p("audio", f"track{num}")
        with open(f"{n}.srt", "w") as f:
            for i, s in enumerate(T["speech"], 1): f.write(f"{i}\n{tc(s['start'], ',')} --> {tc(s['end'], ',')}\n{'[' + s['speaker'] + '] ' if s['speaker'] else ''}{s['text']}{' [?]' if s['uncertain'] else ''}\n\n")
        for k in range(0, math.ceil(dur / 300)):
            run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-ss", k * 300, "-t", 300, "-i", f"{n}.flac", "-lavfi", "showspectrumpic=s=1600x400:legend=1:scale=log", f"{n}_spectrum_{k + 1:02d}.png"])
        tracks.append(T); log(f"  track {num}: {len(T['speech'])} speech line(s), {T['speakers']} speaker(s), {len(T['sounds'])} sound event(s) in {time.time() - t0:.0f}s")
    jsave(job.p("audio.json"), tracks)


# ---------- stage: on-screen text ----------
_ocr = None
def _ocr_init(size):
    global _ocr
    import logging; logging.disable(logging.CRITICAL)
    from rapidocr import RapidOCR
    _ocr = lambda im: eng(im, use_cls=False)
    eng = RapidOCR(params={"Global.max_side_len": 4000, "Det.limit_type": "max", "Det.limit_side_len": size, "Global.text_score": 0.35, "Global.log_level": "critical", "EngineConfig.onnxruntime.intra_op_num_threads": 1})

def _ocr_one(p):
    im = cv2.imread(p); k = 2 if max(im.shape[:2]) < 1000 else 1
    if k > 1: im = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    h, w = im.shape[:2]
    try: r = _ocr(im)
    except Exception as e: return p, None, str(e)[:200]
    if r.txts is None: return p, [], None
    return p, [dict(text=t, score=round(float(s), 3), box=[round(float(b[:, 0].min()) / w, 4), round(float(b[:, 1].min()) / h, 4), round(float(b[:, 0].max()) / w, 4), round(float(b[:, 1].max()) / h, 4)])
               for t, s, b in zip(r.txts, r.scores, np.asarray(r.boxes)) if t.strip()], None

def same_text(a, b):
    if re.findall(r"\d+", a) != re.findall(r"\d+", b): return False      # a changed number is new information
    a, b = re.sub(r"\W", "", a.lower()), re.sub(r"\W", "", b.lower())
    return a == b or (len(a) > 5 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.87)

def stage_text(job, a):
    if not job.video: return
    files = sorted(str(p) for p in job.p("keep").glob("*.jpg")); per, fails, t0 = {}, [], time.time()
    with get_context("spawn").Pool(min(threads(), len(files)), _ocr_init, (max(1280, int(0.6 * max(job.video["width"], job.video["height"]))),)) as pool:
        for i, (p, r, err) in enumerate(pool.imap_unordered(_ocr_one, files, chunksize=2), 1):
            n = int(Path(p).stem[1:])
            if err: fails.append(dict(frame=n, error=err))
            else: per[n] = r
            if i % 100 == 0: log(f"  read {i}/{len(files)} frames")
    fr, end = job.frames(), jload(job.p("frames.json"))["end"]
    runs = []                                    # stretches of video that show the same kept frame
    for f in fr:
        if runs and runs[-1][2] == f["rep"]: continue
        if runs: runs[-1][1] = f["t"]
        runs.append([f["t"], end, f["rep"]])
    done, live = [], []
    for s, e, n in runs:
        nxt = []
        for o in per.get(n, []):
            cx, cy = (o["box"][0] + o["box"][2]) / 2, (o["box"][1] + o["box"][3]) / 2
            m = next((L for L in live if L["end"] >= s - 1e-3 and same_text(L["text"], o["text"]) and abs(L["c"][0] - cx) < .1 and abs(L["c"][1] - cy) < .1), None)
            if m:
                live.remove(m); m["end"] = e; m["c"] = (cx, cy)
                if o["score"] > m["score"]: m.update(text=o["text"], score=o["score"])
            else: m = dict(start=s, end=e, text=o["text"], score=o["score"], box=o["box"], c=(cx, cy))
            nxt.append(m)
        done += live; live = nxt
    done = sorted(done + live, key=lambda L: (L["start"], L["box"][1], L["box"][0]))
    for L in done: L.pop("c")
    jsave(job.p("text.json"), dict(frames_read=len(per), failures=fails, lines=done, per_frame=per))
    log(f"  {len(done)} on-screen text line(s) from {len(per)} frames in {time.time() - t0:.0f}s")


# ---------- outputs ----------
def junk(L): return L["score"] < .6 or (L["score"] < .9 and len(re.sub(r"\W", "", L["text"])) < 2)

def events(job):
    ev = []
    for c in job.info["chapters"]: ev.append((float(c["start_time"]), float(c["end_time"]), "CHAPTER", c.get("tags", {}).get("title", "")))
    for s in (jload(job.p("embedded.json")) or {}).get("subs", []):
        if s["file"]: ev += [(p, q, f"SUBTITLE[{s['language'] or s['stream']}]", t.replace("\n", " / ")) for p, q, t in read_srt(job.p("embedded", s["file"]))]
    for f in sorted([*job.dir.glob("download_*.vtt"), *job.dir.glob("download_*.srt")]): ev += [(p, q, f"SUBTITLE[{f.stem.split('.')[-1]}]", t.replace("\n", " / ")) for p, q, t in read_srt(f)]
    tr = jload(job.p("audio.json")) or []
    for T in tr:
        k = f"[track {T['track']}]" if len(tr) > 1 else ""
        ev += [(s["start"], s["end"], "SPEECH" + k, (f"{s['speaker']}: " if s["speaker"] else "") + s["text"] + (" [unverified]" if s["unlikely"] else " [uncertain]" if s["uncertain"] else "")) for s in T["speech"]]
        said = lambda s: s["label"] in VOICE and any(q["start"] < s["end"] and q["end"] > s["start"] for q in T["speech"])
        ev += [(s["start"], s["end"], "SOUND" + k, f"{s['label']} ({s['peak']:.2f})") for s in T["sounds"] if not said(s)]
    for L in (jload(job.p("text.json")) or {}).get("lines", []):
        if junk(L): continue
        ev.append((L["start"], L["end"], "TEXT", L["text"] + (" [uncertain]" if L["score"] < .7 else "")))
    if job.p("frames.csv").exists():
        shot = 1
        for f in job.frames():
            if f["cut"]: shot += 1; ev.append((f["t"], f["t"], "CUT", f"shot {shot} starts"))
    rv = jload(job.p("review.json")) or {}
    for s in jload(job.p("sheets.json")) or []:
        if s["sheet"] in rv: ev.append((s["start"], s["end"], "SEEN", f"({s['sheet']}) {rv[s['sheet']]}"))
    rank = dict(CHAPTER=0, CUT=1, SEEN=2)
    return sorted(ev, key=lambda e: (round(e[0], 3), rank.get(e[2], 3)))

def coverage(job):
    ok, gap, note, todo = [], [], [], []
    V, E = job.video, jload(job.p("embedded.json")) or {}
    if V:
        F = jload(job.p("frames.json"))
        if not F: gap.append("Frames were not scanned.")
        else:
            ok.append(f"{F['decoded']} video frames decoded, hashed and compared ({F['unique']} are unique).")
            if F["packets"] and F["decoded"] < F["packets"]:
                (gap if F["decode_errors"] else note).append(f"The file holds {F['packets']} video packets and {F['decoded']} frames came out" + ("." if F["decode_errors"] else ", with no decoding errors: the rest are hidden by the file itself (for example, a trimmed start)."))
            if F["decode_errors"]: gap.append(f"{F['decode_errors']} decoder error line(s); see decode_errors.log.")
            if job.duration - F["end"] > 1.0: note.append(f"The picture ends at {tc(F['end'])}, {job.duration - F['end']:.1f}s before the file does.")
            still = F["decoded"] - F["kept"] - F["motion_sampled"]
            ok.append(f"{F['kept']} frames kept at full resolution; {still} others fall under the visible-change threshold against a kept frame.")
            if F["motion_sampled"]: note.append(f"{F['motion_sampled']} frames ({100 * F['motion_sampled'] / F['decoded']:.0f}%) are in-between motion, sampled at {F['motion_fps']}/s. "
                                                "They are in frames.csv and can be viewed with `strip`, but are not on the sheets.")
            sh, rv = jload(job.p("sheets.json")) or [], jload(job.p("review.json")) or {}
            miss = [s["sheet"] for s in sh if s["sheet"] not in rv]
            (todo if miss else ok).append(f"Contact sheets looked at by Claude: {len(sh) - len(miss)} of {len(sh)}." + (f" Still to view: {', '.join(miss[:12])}{' ...' if len(miss) > 12 else ''}" if miss else ""))
            X = jload(job.p("text.json"))
            if not X: gap.append("On-screen text was not read.")
            else:
                (gap if X["failures"] or X["frames_read"] < F["kept"] else ok).append(f"On-screen text read on {X['frames_read']} of {F['kept']} kept frames.")
                low, bad = sum(L["score"] < .7 and not junk(L) for L in X["lines"]), sum(map(junk, X["lines"]))
                if bad: note.append(f"{bad} text reading(s) too weak to trust are left out of the timeline (all are in text.json).")
                if low: note.append(f"{low} on-screen text line(s) are uncertain readings.")
        if V["hdr"]: note.append("HDR video: pictures were tone-mapped to normal range for viewing.")
        if V["interlaced"]: note.append("Interlaced video: fast motion may show comb lines.")
        for i in job.info["extra_video"]: gap.append(f"Second video stream (#{i}) was not analysed.")
    else: note.append("No picture in this file (audio only).")
    post = jload(job.p("post.json")) or {}
    if post.get("other_videos"): gap.append(f"This post holds {len(post['other_videos'])} more video(s), not analysed yet: {', '.join(Path(p).name for p in post['other_videos'])}")
    if V and post.get("best_available", 0) > min(V["width"], V["height"]): note.append(f"Downloaded at {min(V['width'], V['height'])}p; the site offers up to {post['best_available']}p (use --res).")
    if not job.info["audio"]: note.append("No audio track in this file.")
    A = jload(job.p("audio.json"))
    if job.info["audio"] and A is None: gap.append("Audio was not analysed.")
    for T in A or []:
        k = f"Audio track {T['track']}"
        if T.get("silent"): ok.append(f"{k}: checked, digital silence throughout."); continue
        short = T["expected_seconds"] - T["decoded_seconds"]
        (gap if short > 0.5 else ok).append(f"{k}: {min(T['decoded_seconds'], T['expected_seconds']):.1f}s of {T['expected_seconds']:.1f}s decoded and swept.")
        gap += [f"{k}: {p}" for p in T["problems"]]
        if T.get("note"): note.append(f"{k}: {T['note']}.")
        un = [s for s in T["speech"] if s["uncertain"] and not s["unlikely"]]; no = sum(s["unlikely"] for s in T["speech"])
        if no: note.append(f"{k}: {no} line(s) are unverified: words were recognised but no clear voice was detected, so they may be sung lyrics or misheard music.")
        if un: note.append(f"{k}: {len(un)} speech line(s) uncertain, at {', '.join(tc(s['start']) for s in un[:8])}{' ...' if len(un) > 8 else ''}")
    for s in E.get("subs", []): (ok if s["file"] else gap).append(f"Subtitle stream {s['stream']} ({s['codec']}) " + (f"extracted to embedded/{s['file']}." if s["file"] else "could not be turned into text."))
    for s in E.get("other", []): note.append(f"Stream {s['stream']} is {s['kind']} ({s['codec']}); " + (f"saved raw to embedded/{s['file']}, not interpreted." if s["file"] else "could not be saved, not interpreted."))
    return ok, note, todo, gap

def build(job):
    ev = events(job)
    jsave(job.p("timeline.json"), [dict(start=round(s, 3), end=round(e, 3), type=k, text=t) for s, e, k, t in ev])
    lines = [f"# Timeline: {Path(job.src).name}", "", f"Length {tc(job.duration)}. TEXT = read off the screen, SEEN = Claude's notes from looking at the frames.", ""]
    post = jload(job.p("post.json"))
    if post: lines += ["## Post details", *[f"- {k}: {v}" for k, v in post.items() if v and k != "other_videos"], ""]
    lines += [f"[{tc(s)}" + (f" - {tc(e)}" if e - s > .05 else "") + f"] {k}: {t}" for s, e, k, t in ev]
    job.p("timeline.md").write_text("\n".join(lines) + "\n")
    ok, note, todo, gap = coverage(job)
    md = [f"# Coverage: {Path(job.src).name}", ""]
    for h, L in (("Gaps", gap), ("Still to do", todo), ("Know this", note), ("Covered", ok)):
        if L: md += [f"## {h}", *[f"- {x}" for x in L], ""]
    job.p("COVERAGE.md").write_text("\n".join(md))
    return "\n".join(md)


# ---------- commands ----------
STAGES = [("frames", stage_frames), ("sheets", stage_sheets), ("embedded", stage_embedded), ("audio", stage_audio), ("text", stage_text)]

def fetch(url, out, res):
    out.mkdir(parents=True, exist_ok=True)
    js = ["--js-runtimes", "node"] if shutil.which("node") and not shutil.which("deno") else []
    r = run([sys.executable, "-m", "yt_dlp", "--no-playlist", "--no-progress", *js, "-f", "bv*+ba/b", "-S", f"res:{res}", "--write-info-json", "--write-subs", "--sub-langs", "all,-live_chat",
             "-o", str(out / "download_%(autonumber)02d.%(ext)s"), "--print", "after_move:filepath", "--no-simulate", url])
    paths = [p for p in r.stdout.strip().splitlines() if Path(p).exists()]
    if not paths:
        e = r.stderr.strip()[-700:]
        why = ("The site wants a sign-in or suspects a bot, so it will not hand the video to this machine." if re.search(r"sign in|log.?in|not a bot|429|cookies", e, re.I)
               else "This session's network settings block the site." if "403" in e and "proxy" in e.lower() else "The site did not provide a video.")
        die(f"download failed. {why} Uploading the video file works for any platform.\n{e}")
    d = next((jload(p) for p in sorted(out.glob("*.info.json")) if "formats" in jload(p)), {})
    keep = "extractor title description uploader channel upload_date duration view_count like_count comment_count repost_count tags track artist album webpage_url resolution".split()
    jsave(out / "post.json", dict({k: d[k] for k in keep if d.get(k) not in (None, [], "")}, best_available=max([min(f.get("width") or 0, f.get("height") or 0) for f in d.get("formats", [])] or [0]), other_videos=paths[1:]))
    return paths[0]

def _audio_worker(out, lang): stage_audio(Job(out), argparse.Namespace(lang=lang))

def cmd_run(a):
    url = re.match(r"https?://", a.video)
    base = re.sub(r"[^\w.-]+", "_", a.video.split("//")[1] if url else Path(a.video).stem)[:60]
    out = Path(a.out or f"{base}.vx"); out.mkdir(parents=True, exist_ok=True)
    src = fetch(a.video, out, a.res) if url and not (out / "source.json").exists() else None if url else a.video
    if src and not Path(src).is_file(): die(f"no such file: {src}")
    old = jload(out / "source.json")
    if src and not (old and old["path"] == str(Path(src).resolve()) and old["bytes"] == os.path.getsize(src)):
        for f in ("state.json", "review.json"): (out / f).unlink(missing_ok=True)
        probe(src, out)
    job, state = Job(out), jload(out / "state.json", {})
    pic = [a.sheets, a.motion_fps, a.every_frame]
    want = dict(frames=pic, sheets=pic, embedded=[], audio=[a.lang], text=pic)
    todo = [(n, f) for n, f in STAGES if a.force or state.get(n) != want[n]]
    def done(name): state[name] = want[name]; jsave(out / "state.json", state); build(job)
    snd = None
    if any(n == "audio" for n, _ in todo):          # sound runs alongside the frame scan
        (out / "audio.json").unlink(missing_ok=True); state.pop("audio", None)
        snd = get_context("spawn").Process(target=_audio_worker, args=(str(out), a.lang)); snd.start()
    try:
        for name, fn in todo:
            if name == "audio":                      # wait here: text reading and speech slow each other down
                snd.join()
                if snd.exitcode: log(f"audio stage FAILED (exit {snd.exitcode}); run the same command again to retry it")
                else: done("audio")
            else: log(f"{name} ..."); fn(job, a); done(name)
    finally:
        if snd and snd.is_alive(): snd.terminate()
    print(build(job)); print(f"Output folder: {out.resolve()}")

def nearest(fr, spec):
    if str(spec).startswith("#"): return min(int(spec[1:]), len(fr) - 1)
    t = parse_t(spec); best = 0
    for f in fr:
        if f["t"] <= t + 1e-4: best = f["n"]
        else: break
    return best

def cmd_frame(a):
    job = Job(a.dir); fr = job.frames(); d = job.p("zoom"); d.mkdir(exist_ok=True)
    ns = sorted({nearest(fr, s) for s in a.at}); tmp = d / "new"; shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir()
    extract(job, ns, tmp, "png")
    for n in ns:
        im = Image.open(tmp / f"f{n:07d}.png"); suffix = ""
        if a.crop:
            x, y, w, h = (float(v) for v in a.crop.split(",")); W, H = im.size
            im = im.crop((int(x * W), int(y * H), int((x + w) * W), int((y + h) * H))); suffix = "_crop"
            k = max(1, min(6, 1400 // max(im.size)))
            if k > 1: im = im.resize((im.width * k, im.height * k), Image.LANCZOS)
        o = d / f"f{n:07d}{suffix}.png"; im.save(o); print(f"{o.resolve()}  time {tc(fr[n]['t'])}  frame {n}")
    shutil.rmtree(tmp)

def cmd_strip(a):
    job = Job(a.dir); fr = job.frames(); d = job.p("zoom"); d.mkdir(exist_ok=True); s, e = parse_t(a.start), parse_t(a.end)
    ns, last = [], -1e9
    for f in fr:
        if s - 1e-4 <= f["t"] <= e + 1e-4 and (not a.fps or f["t"] - last >= 1 / a.fps - 1e-4): ns.append(f["n"]); last = f["t"]
    if not ns: die("no frames in that range")
    tmp = d / "new"; shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir(); extract(job, ns, tmp, "jpg")
    asp = job.video["width"] / job.video["height"]; w, cols, _ = grid(min(a.per_sheet, len(ns)), asp); h = round(w / asp)
    for k in range(0, len(ns), a.per_sheet):
        o = d / f"strip_{ns[k]:07d}-{ns[min(k + a.per_sheet, len(ns)) - 1]:07d}.jpg"
        draw_sheet([(tmp / f"f{n:07d}.jpg", f"{tc(fr[n]['t'])} #{n}", fr[n]["cut"]) for n in ns[k:k + a.per_sheet]], cols, w, h, o); print(o.resolve())
    shutil.rmtree(tmp); print(f"{len(ns)} frames" + ("" if a.fps else " (every frame in the range)"))

def cmd_listen(a):
    job = Job(a.dir); s, e = parse_t(a.start), parse_t(a.end); idx = job.info["audio"][a.track - 1]
    x, _ = load_pcm(job, idx, s, e); x, _ = to_mono(x); x = x / max(1e-4, float(np.abs(x).max())) * .9
    rec = recognizer(a.lang or "")
    if rec is None: die("speech model missing")
    for p in np.arange(0, len(x) / SR, 25):
        for q, r, t in transcribe(rec, x, p, min(p + 25, len(x) / SR))[0]: print(f"[{tc(s + q)} - {tc(s + r)}] {t}")
    for q, r, n, pr in spans(tag_sounds(x, len(x) / SR) or [], .15): print(f"[{tc(s + q)} - {tc(min(e, s + r))}] sound: {n} ({pr:.2f})")
    o = job.p("zoom"); o.mkdir(exist_ok=True); o = o / f"spectrum_{s:.2f}-{e:.2f}.png"
    run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", job.src, "-map", f"0:{idx}", "-af", f"aresample=async=1:first_pts=0,atrim={s}:{e}", "-f", "wav", o.with_suffix(".wav")])
    run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", o.with_suffix(".wav"), "-lavfi", "showspectrumpic=s=1400x500:scale=log", o]); print(o.resolve())

def cmd_seen(a):
    job = Job(a.dir); sh = [s["sheet"] for s in jload(job.p("sheets.json")) or []]; name = a.sheet if a.sheet.startswith("sheet_") else f"sheet_{int(a.sheet):03d}"
    if name not in sh: die(f"no {name}; there are {len(sh)} sheets")
    if len(a.notes.split()) < 5: die("write down what the sheet shows, not just that it was viewed")
    rv = jload(job.p("review.json")) or {}; rv[name] = a.notes; jsave(job.p("review.json"), rv); build(job)
    left = [s for s in sh if s not in rv]; print(f"{len(rv)} of {len(sh)} sheets viewed" + (f"; next: {job.p('sheets', left[0] + '.jpg').resolve()}" if left else "; all done"))

def cmd_status(a): print(build(Job(a.dir)))

def cmd_find(a):
    job = Job(a.dir); build(job); q = a.query.lower(); hits = [e for e in jload(job.p("timeline.json")) if q in e["text"].lower()]
    for e in hits: print(f"[{tc(e['start'])} - {tc(e['end'])}] {e['type']}: {e['text']}")
    print(f"{len(hits)} match(es)")

def main():
    P = argparse.ArgumentParser(prog="vx", description=__doc__); S = P.add_subparsers(required=True)
    def add(n, f, h): p = S.add_parser(n, help=h); p.set_defaults(f=f); return p
    p = add("run", cmd_run, "analyse a video file or link (re-running resumes)"); p.add_argument("video"); p.add_argument("-o", "--out")
    p.add_argument("--sheets", type=int, help="contact sheets to aim for (default 8-60 by length); more means denser motion sampling")
    p.add_argument("--motion-fps", type=float, help="fix the sampling rate for motion instead of choosing it"); p.add_argument("--every-frame", action="store_true", help="keep every frame that is not an exact copy")
    p.add_argument("--res", type=int, default=1080, help="for links: preferred picture size (2160 for 4K)"); p.add_argument("--lang", help="spoken language code, if detection gets it wrong"); p.add_argument("--force", action="store_true")
    p = add("frame", cmd_frame, "exact full-resolution frame(s)"); p.add_argument("dir"); p.add_argument("at", nargs="+", help="time (75.2, 1:15.2) or #frame"); p.add_argument("--crop", help="x,y,w,h as fractions 0-1; small areas are enlarged")
    p = add("strip", cmd_strip, "contact sheets of a time range, every frame unless --fps"); p.add_argument("dir"); p.add_argument("start"); p.add_argument("end"); p.add_argument("--fps", type=float); p.add_argument("--per-sheet", type=int, default=20)
    p = add("listen", cmd_listen, "second pass over a stretch of audio"); p.add_argument("dir"); p.add_argument("start"); p.add_argument("end"); p.add_argument("--track", type=int, default=1); p.add_argument("--lang")
    p = add("seen", cmd_seen, "record what a contact sheet shows"); p.add_argument("dir"); p.add_argument("sheet"); p.add_argument("notes")
    p = add("status", cmd_status, "print the coverage report"); p.add_argument("dir")
    p = add("find", cmd_find, "search speech, text, sounds and notes"); p.add_argument("dir"); p.add_argument("query")
    a = P.parse_args(); a.f(a)

if __name__ == "__main__": main()
