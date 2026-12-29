"""video-mode: full-coverage video analysis.

Every decoded frame gets a row in frames.csv and every second of audio is swept, so whatever is
not represented in the output is listed in COVERAGE.md instead of being dropped silently.
"""
import argparse, heapq, shlex, csv, difflib, hashlib, json, math, os, re, shutil, subprocess, sys, time
from itertools import permutations
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HOME = Path(os.environ.get("VIDEO_MODE_HOME", Path.home() / ".cache/video-mode"))
MODELS = HOME / "models"
SR = 16000


# ---------- helpers ----------
def log(*a): print("[vx]", *a, file=sys.stderr, flush=True)

def die(msg): sys.exit(f"[vx] ERROR: {msg}")

def tc(t, sep="."):
    ms = int(round(max(t, 0) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{sep}{ms % 1000:03d}"

def ts(t):
    """Short time for people: 1:07.533"""
    ms = int(round(max(t, 0) * 1000)); return f"{ms // 60000}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"

def parse_t(s):
    sec = 0.0
    for p in str(s).split(":"): sec = sec * 60 + float(p)
    return sec

def run(cmd, **k): return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, errors="replace", **k)

def run_bytes(cmd): return subprocess.run([str(c) for c in cmd], capture_output=True).stdout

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
        with open(self.p("frames.csv")) as f: return [dict(n=int(r["frame"]), t=float(r["time"]), cut=int(r["cut"]), motion=float(r["motion"])) for r in csv.DictReader(f)]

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
    log(f"{Path(src).name}: {ts(dur)}, " + (f"{info['video']['width']}x{info['video']['height']} {info['video']['codec']}, " if vids else "no video, ") +
        f"{len(info['audio'])} audio, {len(info['subs'])} subtitle, {len(info['other'])} other stream(s)")


# ---------- stage: frames ----------
BLOCK = 10                 # size of one watched region, in pixels of the 640-wide working copy

def look_budget(sec):
    """How many whole frames to lay out for viewing. Grows slowly: about 58 for 15 s, 105 for 60 s, 173 for 180 s."""
    return round(12 + 12 * math.sqrt(max(sec, 1)))

def block_max(img):
    return cv2.resize(img, (img.shape[1] // BLOCK, img.shape[0] // BLOCK), interpolation=cv2.INTER_AREA).max(axis=2)

def rate(s):
    try: a, b = str(s).split("/"); return min(240.0, int(a) / int(b)) or 30.0
    except (ValueError, ZeroDivisionError): return 30.0

def scan(job):
    """Decode every frame once. Returns timing, a change map per frame (camera movement removed) and overall change."""
    v, disp = job.video, job.vf_display()
    sc = min(1.0, 640 / max(v["width"], v["height"]))
    W, H = (max(4 * BLOCK, round(x * sc / BLOCK) * BLOCK) for x in (v["width"], v["height"]))
    hashf = job.p("frames.hash")
    cmd = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", job.src,
           "-map", f"0:{v['index']}", *passthrough(), "-enc_time_base", "-1", "-f", "framehash", "-hash", "murmur3", hashf,
           "-map", f"0:{v['index']}", *passthrough(), "-vf", (disp + "," if disp else "") + f"scale={W}:{H}:flags=area", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    maps, blinks, whole, moves, prev, prev2, size = [], [], [], [], None, None, W * H * 3
    every = max(1, round(rate(v.get("fps")) / 10)); cs = (320, max(16, round(320 * H / W))) if W >= H else (max(16, round(320 * W / H)), 320); fine = max(1, round(rate(v.get("fps")) / 30)); views, cam, crew = [], [], ThreadPoolExecutor(1)
    shift = lambda im, x, y: cv2.warpAffine(im, np.float32([[1, 0, x], [0, 1, y]]), (W, H), borderMode=cv2.BORDER_REPLICATE)
    small = (160, max(16, round(160 * H / W))) if W >= H else (max(16, round(160 * W / H)), 160)
    win = cv2.createHanningWindow(small, cv2.CV_32F); k = W / small[0]; film = []
    with open(job.p("decode_errors.log"), "w") as errf:
        pr = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=errf)
        while len(buf := pr.stdout.read(size)) == size:
            im = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
            g = cv2.resize(cv2.cvtColor(im, cv2.COLOR_RGB2GRAY), small, interpolation=cv2.INTER_AREA).astype(np.float32)
            if prev is None: maps.append(np.zeros((H // BLOCK, W // BLOCK), np.uint8)); blinks.append(maps[-1]); whole.append(0.0); moves.append((0.0, 0.0))
            else:
                d = block_max(cv2.absdiff(im, prev[0])); whole.append(float(d.mean())); mv = (0.0, 0.0)
                if whole[-1] > .3:
                    (dx, dy), sure = cv2.phaseCorrelate(prev[1], g, win)
                    if sure > .15 and .15 < abs(dx) + abs(dy) < 40:
                        mv = (dx * k, dy * k)
                        d = np.minimum(d, block_max(cv2.absdiff(im, shift(prev[0], *mv))))
                maps.append(d); moves.append(mv); blinks.append(np.zeros_like(d))
                if prev2 is not None and min(whole[-1], whole[-2]) > .3 and int(np.minimum(d, maps[-2]).max()) > 16:
                    d2 = block_max(cv2.absdiff(im, prev2[0])); m2 = (mv[0] + moves[-2][0], mv[1] + moves[-2][1])
                    if abs(m2[0]) + abs(m2[1]) > .15: d2 = np.minimum(d2, block_max(cv2.absdiff(im, shift(prev2[0], *m2))))
                    blinks[-2] = cv2.subtract(np.minimum(d, maps[-2]), d2)          # differs from both neighbours, which agree with each other
            prev2 = prev; prev = (im, g)
            t = len(maps) - 1
            if t % fine == 0:
                film.append((t, cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 82])[1]))         # kept small in memory, for the motion trace
                views.append((t, cv2.resize(cv2.cvtColor(im, cv2.COLOR_RGB2GRAY), cs, interpolation=cv2.INTER_AREA)))
                if len(views) > 1 and t - views[0][0] >= every: cam.append(crew.submit(camera_steps, views)); views = views[-1:]
        if len(views) > 1: cam.append(crew.submit(camera_steps, views))
        pr.wait()
    if not maps: die("no video frames could be decoded; see decode_errors.log")
    tb, meta = 1.0, []
    for line in open(hashf):
        if line.startswith("#tb 0:"): x, y = line.split(":")[1].split("/"); tb = int(x) / int(y)
        elif not line.startswith("#"): c = [x.strip() for x in line.split(",")]; meta.append((int(c[2]) * tb, int(c[3]) * tb, c[5]))
    hashf.unlink()
    if len(meta) != len(maps): die(f"internal mismatch: {len(meta)} hashed frames but {len(maps)} compared")
    return meta, np.stack(maps), np.stack(blinks), np.array(whole), np.array(moves), [q for f in cam for q in f.result()], film

def own_movement(maps, cuts, times, end):
    """Per shot: how strongly something moves by itself, and where. Not exact enough to be stated as a fact (depth looks like movement when the
    camera travels), but good enough to say which shots deserve a second look: [(start, end, strength, [x, y, w, h])]."""
    edges = sorted({0, len(maps), *(int(n) for n in np.flatnonzero(cuts))}); out = []; gh, gw = maps.shape[1:]
    for a, b in zip(edges, edges[1:]):
        p, q = float(times[a]), float(times[b]) if b < len(times) else float(end)
        if q - p < .5 or b - a < 4: continue
        step = max(1, round(.1 * (b - a) / (q - p))); m = maps[a + 1:b].astype(np.float32); m = np.stack([m[i:i + step].max(0) for i in range(0, len(m), step)]); share = (m > 12).mean(0); hot = (share > .2).astype(np.uint8)
        if hot.sum() < 2: continue
        n, lab, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(hot, np.ones((3, 3), np.uint8))); best = sorted(range(1, n), key=lambda i: -float((share * (lab == i)).sum()))[:2]
        x0, y0 = min(st[i][0] for i in best) / gw, min(st[i][1] for i in best) / gh; x1, y1 = max(st[i][0] + st[i][2] for i in best) / gw, max(st[i][1] + st[i][3] for i in best) / gh
        out.append((round(p, 3), round(q, 3), round(float((share * hot).sum()) / hot.size * 100, 2), [round(float(v), 3) for v in (x0, y0, x1 - x0, y1 - y0)]))
    return out

LANES, LANE = 4, 120

def movers(m):
    """What moves, from maps of change [time, rows, columns] (the camera's movement removed): the row and the column that cross the most movement,
    and up to two small spots that keep moving, which a large body passing by would hide: [(rows and columns mask, peak row, peak column)]."""
    whole = np.clip(m.astype(np.float32) - 10, 0, 60).mean(0); k = max(1, len(m) // 150); m = np.clip(np.stack([m[i:i + k].max(0) for i in range(0, len(m), k)]).astype(np.float32) - 10, 0, 60); whole = np.clip(whole - np.median(whole), 0, None); wide = lambda v: int(cv2.blur(v[None], (3, 1))[0].argmax()); main = wide(whole.sum(1)), wide(whole.sum(0))
    m = np.clip(m - np.median(m, axis=(1, 2), keepdims=True), 0, None); power, steady = m.mean(0), (m > 4).mean(0); z = m - m.mean(0); norm = np.sqrt((z ** 2).sum(0)) + 1e-6; left = np.ones(power.shape, bool); score0 = cv2.blur((np.sqrt(power) * steady ** 1.5).astype(np.float32), (3, 3)); small = []
    for _ in range(4):
        score = score0 * left; r, c = np.unravel_index(int(score.argmax()), score.shape)
        if len(small) == 2 or score[r, c] < .05 or steady[r, c] < .15: break
        me = z[:, max(0, r - 1):r + 2, max(0, c - 1):c + 2].mean((1, 2)); like = (z * me[:, None, None]).sum(0) / (norm * (np.sqrt((me ** 2).sum()) + 1e-6)); on = ((score > .22 * score[r, c]) & (like > .3)).astype(np.uint8); on[r, c] = 1
        lab = cv2.connectedComponents(cv2.dilate(on, np.ones((3, 3), np.uint8)))[1]; g = (lab == lab[r, c]) & (on > 0); left &= ~(cv2.dilate(g.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
        if g.any(1).sum() < .34 * g.shape[0] and g.any(0).sum() < .34 * g.shape[1]: small.append((g, r, c))
    return main, small

def trace_lanes(film, maps, cuts, times, only=None):
    """For each shot, or 12 s of a long one: thin lines through what moves, enlarged to the size of the movement, from every frame."""
    edges = sorted({0, len(maps), *(int(n) for n in np.flatnonzero(cuts))}); gh, gw = maps.shape[1:]; parts = []; T = [n for n, _ in film]; strips = [np.zeros((len(film), LANE, 3), np.uint8) for _ in range(LANES)]
    for a, b in zip(edges, edges[1:]):
        k = max(1, math.ceil((times[b - 1] - times[a]) / 12)); e = [a + round(i * (b - a) / k) for i in range(k + 1)]
        for p, q in zip(e, e[1:]):
            i, j = np.searchsorted(T, p), np.searchsorted(T, q)
            if j - i < 1: continue
            F = [cv2.imdecode(f, cv2.IMREAD_COLOR) for _, f in film[i:j]]; H, W = F[0].shape[:2]; (row, col), G = (only, []) if only else movers(maps[p + 1:q]) if q - p > 2 else ((gh // 2, gw // 2), []); full = (0.0, 1.0)
            lanes = [(0, "upright", full, full, .5, (col + .5) / gw), (1, "level", full, full, (row + .5) / gh, .5)]          # two lines right across the picture ...
            for n, (g, r, c) in enumerate(G, 2):                                                                            # ... and the small busy spots enlarged
                rr, cc = np.flatnonzero(g.any(1)), np.flatnonzero(g.any(0)); y0, y1, x0, x1 = rr[0] / gh, (rr[-1] + 1) / gh, cc[0] / gw, (cc[-1] + 1) / gw
                def span(u, v, least): w = min(1, max((v - u) * 1.35, least)); m = min(max((u + v) / 2, w / 2), 1 - w / 2); return m - w / 2, m + w / 2
                ys, xs = span(y0, y1, .16), span(x0, x1, .16); py, px = (r + .5) / gh, (c + .5) / gw
                # along which direction does it move? brightness change that goes with the slope across, or with the slope up and down
                Y0, Y1, X0, X1 = int(ys[0] * H), max(int(ys[1] * H), int(ys[0] * H) + 8), int(xs[0] * W), max(int(xs[1] * W), int(xs[0] * W) + 8); C = [cv2.GaussianBlur(cv2.cvtColor(f[Y0:Y1, X0:X1], cv2.COLOR_RGB2GRAY), (5, 5), 0).astype(np.float32) for f in F[::max(1, len(F) // 60)]]; ex = ey = 0.0
                for u, v in zip(C, C[1:]): dt = v - u; gx, gy = cv2.Sobel(v, cv2.CV_32F, 1, 0), cv2.Sobel(v, cv2.CV_32F, 0, 1); ex += float(np.abs((dt * gx).sum()) / ((gx ** 2).sum() + 1)); ey += float(np.abs((dt * gy).sum()) / ((gy ** 2).sum() + 1))
                lanes.append((n, "level" if ex > ey else "upright", ys, xs, py, px))
            for l, (n, way, ys, xs, py, px) in enumerate(lanes):
                h = max(1, max(W, H) // 200)
                for f, im in enumerate(F):
                    if way == "level": y = int(py * H); v = im[max(0, y - h):y + h + 1, int(xs[0] * W):max(int(xs[1] * W), int(xs[0] * W) + 4)].mean(0)[None]
                    else: x = int(px * W); v = im[int(ys[0] * H):max(int(ys[1] * H), int(ys[0] * H) + 4), max(0, x - h):x + h + 1].mean(1)[None]
                    strips[l][i + f] = cv2.resize(v.astype(np.float32), (LANE, 1), interpolation=cv2.INTER_AREA if v.shape[1] > LANE else cv2.INTER_LINEAR)[0]
            mid = F[len(F) // 2]; thumb = cv2.resize(mid, (round(62 * W / H), 62), interpolation=cv2.INTER_AREA); parts.append((float(times[p]), [(n, way, *(round(float(v), 3) for v in (*ys, *xs, py, px))) for n, way, ys, xs, py, px in lanes], thumb))
    return dict(t=times[T], strips=np.stack(strips), parts=np.array([p for p, *_ in parts]), lanes=np.array(json.dumps([l for _, l, _ in parts])), **{f"thumb{i}": t for i, (*_, t) in enumerate(parts)})

def camera_steps(views):
    """One reading over the whole step; when that is unclear (fast, shaky, or much else is moving), frame by frame."""
    (a, x), (b, y) = views[0], views[-1]; m = camera_step(x, y)
    return [(a, b, m)] if m or len(views) < 3 else [(p, q, camera_step(u, v, .15)) for (p, u), (q, v) in zip(views, views[1:])]

def camera_step(a, b, sure=.4):
    """How the view as a whole moved from picture a to b: right, down (fractions of the picture), zoom, turn in degrees. None when unclear."""
    p = cv2.goodFeaturesToTrack(a, 300, .002, 9)
    if p is None or len(p) < 12: return None
    q, ok, _ = cv2.calcOpticalFlowPyrLK(a, b, p, None, winSize=(21, 21), maxLevel=4); ok = ok.ravel() == 1
    if ok.sum() < 12: return None
    M, inl = cv2.estimateAffinePartial2D(p[ok], q[ok], ransacReprojThreshold=1.5)
    if M is None or inl.mean() < sure or inl.sum() < 12 or sure < .4 and inl.sum() < 36: return None
    h, w = a.shape; c = M @ np.array([w / 2, h / 2, 1]); r = p[ok][inl.ravel() == 1].reshape(-1, 2)
    if np.ptp(r[:, 0]) < .5 * w or np.ptp(r[:, 1]) < .35 * h: return None               # only one object agrees, not the scene
    return -(c[0] / w - .5), -(c[1] / h - .5), math.log(max(1e-3, math.hypot(M[0, 0], M[1, 0]))), math.degrees(math.atan2(-M[1, 0], M[0, 0]))

def camera_gaps(cam, times, cuts, whole):
    """Stretches in which most of the picture changes but no movement could be measured: whip pans, spins, heavy blur."""
    G = []
    for a, b, m in cam:
        if m or cuts[a + 1:b + 1].any() or np.median(whole[a + 1:b + 1]) < 12: continue
        if G and a <= G[-1][1] + 1: G[-1][1] = b
        else: G.append([a, b])
    return [(float(times[a]), float(times[b])) for a, b in G if times[b] - times[a] >= .2]

def camera_hold(cam, times, cuts, end):
    """How steadily the camera is held, shot by shot: what is left of its movement, in % of the picture per second, once the smooth part is taken
    out. Checked on 72 videos described by people: 35 of 36 they called shaky are above .9; steady ones are below .5."""
    edges = sorted({0, len(times), *(int(n) for n in np.flatnonzero(cuts))}); out = []
    for a, b in zip(edges, edges[1:]):
        p, q = float(times[a]), float(times[b]) if b < len(times) else float(end); V = []
        if q - p < 1.5: continue
        for u, v, m in cam:
            dt = float(times[min(v, len(times) - 1)] - times[u])
            if m is not None and a <= u and v < b and 0 < dt <= .25: V.append((float(times[u]), m[0] / dt, m[1] / dt))
        if len(V) < 8: continue
        V = np.array(V, float); n = max(3, round(.8 / max(1e-3, float(np.median(np.diff(V[:, 0])))))) | 1; left = [V[:, k] - np.convolve(np.pad(V[:, k], n // 2, "edge"), np.ones(n) / n, "valid") for k in (1, 2)]; j = float(np.median(np.hypot(*left))) * 100
        w = "no hand shake" if j < .5 else None if j < 1 else "held by hand: " + ("slightly unsteady" if j < 3 else "shakes" if j < 8 else "shakes strongly")
        if w and out and out[-1][2] == w and p - out[-1][1] < 2: out[-1] = (out[-1][0], q, w)
        elif w: out.append((p, q, w))
    return out

def camera_moves(cam, times, cuts, whole):
    """[(start, end, words)] for every stretch in which the view keeps going one way, plus shaking and what could not be measured."""
    gaps = camera_gaps(cam, times, cuts, whole)
    names = ((("left", "right"), .05, "moves {}"), (("up", "down"), .06, "tilts/moves {}"), (("out", "in"), .06, "zooms/moves {}"), (("anticlockwise", "clockwise"), 4, "turns {}")); out = []
    shots = [0, *np.flatnonzero(cuts).tolist(), len(times)]
    for p, q in zip(shots, shots[1:]):
        S = [(a, b, m) for a, b, m in cam if a >= p and b < q and m]
        if len(S) < 3: continue
        R = np.array([m for _, _, m in S]); W_ = np.array([b - a for a, b, _ in S], float)[:, None]; near_ = [np.median((R / W_)[max(0, k - 3):k + 4], axis=0) for k in range(len(S))]
        S = [s for s, m, w, r in zip(S, R, W_, near_) if np.abs(m / w - r)[:2].max() * w[0] < .02 + .5 * np.abs(r[:2]).max() * w[0]]          # a reading unlike its neighbours is a slip
        if len(S) < 3: continue
        A = np.array([m for _, _, m in S]); own = []; t0, t1 = np.array([times[a] for a, _, _ in S]), np.array([times[b] for _, b, _ in S])
        for i, (words, enough, say) in enumerate(names):
            v = A[:, i]; sm = np.array([v[np.abs((t0 + t1) / 2 - (x + y) / 2) <= .35].mean() for x, y in zip(t0, t1)]); run_ = []
            for k in range(len(v)):                     # a run ends when the direction turns or the view rests
                go = 0 if abs(sm[k]) < .15 * enough * (t1[k] - t0[k]) else int(np.sign(sm[k]))
                if run_ and run_[-1][2] == go and t0[k] - t1[run_[-1][1]] < .5 and not any(p_ < t0[k] and q_ > t1[run_[-1][1]] for p_, q_ in gaps): run_[-1][1] = k
                else: run_.append([k, k, go])
            for a, b, go in run_:
                total = float(v[a:b + 1].sum())
                if go and abs(total) >= enough and np.sign(total) == go:
                    size = f"{abs(total):.0f} degrees" if i == 3 else f"{100 * (math.exp(abs(total)) - 1):.0f}%" if i == 2 else f"{100 * abs(total):.0f}% of the picture"
                    own.append((abs(total) / enough, float(t0[a]), float(t1[b]), say.format(words[total > 0]) + f" ({size})"))
        own = sorted(sorted(own, reverse=True)[:3 + round(.5 * (t1[-1] - t0[0]))], key=lambda e: e[1]); G = []                                # the clearest moves; what happens together goes on one line
        for r, a, b, say in own:
            g = next((g for g in G if min(b, g[1]) - max(a, g[0]) > .6 * (max(b, g[1]) - min(a, g[0]))), None)
            if g: g[0], g[1] = min(a, g[0]), max(b, g[1]); g[2].append(say)
            else: G.append([a, b, [say]])
        out += [(a, b, ", ".join(w)) for a, b, w in G]
        jit = np.abs(np.diff(A[:, :2], axis=0)).sum(axis=1)
        jit = jit / np.maximum(1e-3, np.diff((t0 + t1) / 2)) / 10
        if len(jit) > 6 and np.median(jit) > .012: out.append((float(t0[0]), float(t1[-1]), "shakes (hand-held)"))
    return sorted(out + [(a, b, "moves or turns too fast or blurred to measure; look at a strip for the direction") for a, b in gaps])

def find_cuts(whole, fps):
    cuts, r = np.zeros(len(whole), bool), max(12, round(.4 * fps))
    for n in range(1, len(whole)):
        near = np.concatenate([whole[max(1, n - r):n], whole[n + 1:n + 1 + r]])
        if not len(near): cuts[n] = whole[n] > 12; continue
        big = near > .25 * near.max()                   # 30 fps material in a 60 fps file repeats frames; judge against the frames that do move
        cuts[n] = whole[n] > max(12.0, 3.5 * float(np.median(near[big] if big.mean() > .3 else near))) or whole[n] > max(30.0, 2 * float(near.max()))      # second rule: from a calm shot into a lively one
    return cuts

def find_events(maps, blinks, cuts, whole, fps):
    """Regions that change far more abruptly than they do just before and after: pop-ups, flashes, vanishing
    or fast-moving things, switches. Steady motion raises the baseline and is ignored here."""
    T, h, w = maps.shape; k = max(1, round(fps / 30)); live, done = [], []
    floor = float(np.clip(5 + 5 * np.percentile(maps[:: max(1, T // 400)], 75), 5, 16))      # clean screen recordings allow a much finer threshold
    pad = np.concatenate([maps[:1]] * (9 * k) + [maps] + [maps[-1:]] * (9 * k))
    lively = np.array([whole[max(0, n - 6):n + 7].max() for n in range(T)]); repeats = float((whole < .2 * lively).mean()) if T > 1 else 0
    if repeats > .12: pad = np.maximum(pad, np.concatenate([pad[:1], pad[:-1]]))            # uneven repeats: compare with the livelier of two neighbours
    for c in range(0, T, 600):
        n = np.arange(c, min(T, c + 600)); at = lambda sign: np.sort(np.stack([pad[n + 9 * k + sign * o * k] for o in (2, 3, 5, 7, 9)]), axis=0)[2]
        base = np.maximum(at(-1), at(1)).astype(np.float32); cur = maps[n].astype(np.float32); hot = (cur > floor) & (cur > 2.5 * base + .4 * floor)
        for i in np.flatnonzero(hot.any(axis=(1, 2)) & ~cuts[n]):
            t = int(n[i]); cnt, lab, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(hot[i].astype(np.uint8), np.ones((3, 3), np.uint8)))
            for q in range(1, cnt):
                m = (lab == q) & hot[i]; area, peak = int(m.sum()), float((cur[i] - base[i])[m].max())
                if peak < 1.4 * floor and area < 3: continue
                x, y, bw, bh = st[q][:4]; b = [int(x), int(y), int(x + bw), int(y + bh)]
                def joins(e):                           # the same thing one moment later: close by, of similar size, and not growing into half the picture
                    l = e["last"]
                    if t - e["b"] > 2 * k or not (l[0] - 3 <= b[2] and b[0] - 3 <= l[2] and l[1] - 3 <= b[3] and b[1] - 3 <= l[3]): return False
                    if t - e["b"] == 1 and e["a"] == e["b"] and overlap(e["box"], b) > .6: return False      # on, then off: one brief thing, kept as its two edges
                    B = e["box"]; grown = (max(B[2], b[2]) - min(B[0], b[0])) * (max(B[3], b[3]) - min(B[1], b[1])); A = lambda r: (r[2] - r[0]) * (r[3] - r[1])
                    return max(A(l), A(b)) < 6 * min(A(l), A(b)) and grown < max(.3 * h * w, 1.5 * A(B))
                e = next((e for e in live if joins(e)), None); power = 2 * peak * area ** .25
                if e:
                    e["b"] = t; e["last"] = b; e["box"] = [min(e["box"][0], b[0]), min(e["box"][1], b[1]), max(e["box"][2], b[2]), max(e["box"][3], b[3])]; e["n"] += 1
                    if power > e["power"]: e["power"], e["at"] = power, t
                else: live.append(dict(a=t, b=t, box=b, last=b, power=power, at=t, n=1))
            done += [e for e in live if t - e["b"] > 2 * k]; live = [e for e in live if t - e["b"] <= 2 * k]
    ev = done + live
    for t in np.flatnonzero((blinks > 16).any(axis=(1, 2))):      # things there for a single frame, found even inside constant movement
        t = int(t); hot = blinks[t] > 16; cnt, lab, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(hot.astype(np.uint8), np.ones((3, 3), np.uint8)))
        for q in range(1, cnt):
            m = (lab == q) & hot; area, peak = int(m.sum()), float(blinks[t][m].max())
            if t + 1 >= T or cuts[t + 1] and cuts[t] or area < 2 or peak < 22: continue
            x, y, bw, bh = st[q][:4]; b = [int(x), int(y), int(x + bw), int(y + bh)]
            if any(e["a"] == t and e["b"] == t and overlap(e["box"], b) > .7 and area_(e["box"]) < 2.5 * area_(b) for e in ev): continue
            ev.append(dict(a=t, b=t, box=b, last=b, power=2 * peak * area ** .25, at=t, n=1, off=t + 1, blink=True))
    ev.sort(key=lambda e: e["a"])
    # pair an appearance with the matching disappearance
    for i, e in enumerate(ev):
        if "blink" in e: continue
        lim = next((int(c) for c in np.flatnonzero(cuts[e["b"] + 1:e["b"] + 1 + int(4 * fps)]) + e["b"] + 1), None)
        for f in ev[i + 1:]:
            if f["a"] - e["b"] > 4 * fps or (lim and f["a"] >= lim): break
            if "was" not in f and "blink" not in f and overlap(e["box"], f["box"]) > .45: e["off"] = f["a"]; e["to"] = ev.index(f); f["was"] = i; break
        if "off" not in e and lim and lim - e["b"] < 2 * fps: e["off"] = lim
    return ev

def area_(r): return max(1, (r[2] - r[0]) * (r[3] - r[1]))

def overlap(a, b):
    i = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1])); A = lambda r: max(1, (r[2] - r[0]) * (r[3] - r[1]))
    return i / min(A(a), A(b))

def choose_frames(whole, times, cuts, want):
    """Whole frames to look at: every shot's first and last frame, the rest spread half by time and half by how much changes.
    And frames to read text from: never more than .4 s apart while anything changes."""
    T = len(times); must = {0, T - 1} | {int(n) for n in np.flatnonzero(cuts)} | {int(n) - 1 for n in np.flatnonzero(cuts)}
    change = np.minimum(whole, 14); gap = np.diff(times, prepend=times[0]); way = np.cumsum(change / max(1e-6, change.sum()) + gap / max(1e-6, gap.sum()))
    picks = sorted({min(p, T - 1) for p in must | {int(np.searchsorted(way, x)) for x in np.linspace(0, way[-1], max(8, want - len(must)), endpoint=False)}}); P, read = set(picks), []
    for n in range(T):
        if not read or n in P and times[n] - times[read[-1]] > .2 or cuts[n] or times[n] - times[read[-1]] >= .4 and whole[read[-1] + 1:n + 1].sum() > .5: read.append(n)
    return picks, read

def rank_events(ev, cuts, fps, T, size):
    """Decide which frames show each sudden change, and how much it stands out from others around it (dust on old film,
    falling snow or sparks are common where they occur, so each one ranks low there)."""
    C = np.flatnonzero(cuts); A, P, S = (np.array([f(e) for e in ev]) if ev else np.zeros(0) for f in (lambda e: e["a"], lambda e: e["power"], lambda e: int(np.searchsorted(C, e["a"], "right"))))
    for i, e in enumerate(ev):
        hold = max(1, round(fps / 15)); stop = e.get("off", T) - 1; c = np.flatnonzero(cuts[e["b"] + 1:e["b"] + 2 + hold]); stop = min(stop, e["b"] + int(c[0]) if len(c) else T - 1)
        settled = min(e["b"] + hold, stop, T - 1); long = e["b"] - e["a"] >= 3
        e["show"] = sorted({e["a"], e["at"], settled}) if long else sorted({e["a"], settled}) if e["b"] > e["a"] else [settled] if "off" in e else [max(0, e["a"] - 1), settled]
        if long and e["b"] - e["a"] > fps: e["show"] = sorted({*e["show"], *range(e["a"], e["b"], max(1, round((e["b"] - e["a"]) / 5)))})
        o = P[(np.abs(A - e["a"]) < 1.5 * fps) & (S == S[i]) & (np.arange(len(ev)) != i)]
        e["rank"] = e["power"] / (15 + (float(np.percentile(o, 60)) * min(1, len(o) / 20) if len(o) > 5 else 0)) * (.4 if "was" in e else 1)
        if "off" in e and "to" in e:                    # it came, stayed a few frames and left the same spot: a real thing, not dust
            f = ev[e["to"]]; B, F = e["box"], f["box"]; same = overlap(B, F) * min(area_(B), area_(F)) / max(area_(B), area_(F)) * min(e["power"], f["power"]) / max(e["power"], f["power"])
            if e["off"] - e["a"] >= max(2, round(fps / 12)): e["rank"] *= 1 + 2 * same
        e["norm"] = [round(e["box"][0] / size[0], 4), round(e["box"][1] / size[1], 4), round(e["box"][2] / size[0], 4), round(e["box"][3] / size[1], 4)]

CROWD = .15

def pick_closeups(ev, room, whole):
    """The changes worth an enlarged picture, strongest first, within `room` tiles. Every picture already given to the same half
    second makes the next one there count for less, so that one restless passage cannot use up the room."""
    out, used, spent = [], 0, []; heap = [(-e["rank"], i, 0) for i, e in enumerate(ev) if e["rank"] >= .8]; heapq.heapify(heap)
    while heap:
        _, i, known = heapq.heappop(heap); e = ev[i]; near = sum(abs(t - e["time"]) < .5 for t in spent)
        if near > known: heapq.heappush(heap, (-e["rank"] / (1 + CROWD * near), i, near)); continue
        N = (e["norm"][2] - e["norm"][0]) * (e["norm"][3] - e["norm"][1])
        def shown(n): return any(n in o["show"] and covers(o["norm"], e["norm"]) > .8 and (o["norm"][2] - o["norm"][0]) * (o["norm"][3] - o["norm"][1]) < 4 * N for o in out)
        new = [n for n in e["show"] if not shown(n)]
        if e["at"] not in new and e["show"][-1] not in new: continue
        if used + len(new) <= max(20, room): e["show"] = new; out.append(e); used += len(new); spent += [e["time"]] * len(new)
    return out

def stage_frames(job, a):
    if not job.video: return
    t0 = time.time(); meta, maps, blinks, whole, moves, cam, film = scan(job); T = len(meta); times = np.array([m[0] for m in meta])
    end = meta[-1][0] + (meta[-1][1] or (times[-1] - times[0]) / max(1, T - 1)); fps = (T - 1) / max(1e-6, times[-1] - times[0]) if T > 1 else 30
    cuts = find_cuts(whole, fps); np.savez(job.p("trace.npz"), **trace_lanes(film, maps, cuts, times)); ev = find_events(maps, blinks, cuts, whole, fps); gh, gw = maps.shape[1:]
    want = look_budget(end); picks, read = choose_frames(whole, times, cuts, want); rank_events(ev, cuts, fps, T, (gw, gh))
    for e in ev: e["time"] = round(float(times[e["a"]]), 4); e["gone"] = round(float(times[e["off"]]), 4) if e.get("off", T) < T else None
    real = sorted(ev, key=lambda e: -e["rank"])[:4 * want]; keep = sorted(set(picks) | set(read) | {n for e in real for n in (*e["show"], e["a"])})
    shutil.rmtree(job.p("keep"), ignore_errors=True); job.p("keep").mkdir(); extract(job, keep, job.p("keep"), "jpg")
    with open(job.p("frames.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow("frame time hash cut change camera_x camera_y busiest_region motion".split())
        for i, (t, _, h) in enumerate(meta): w.writerow([i, f"{t:.6f}", h, int(cuts[i]), f"{whole[i]:.2f}", f"{moves[i][0]:.1f}", f"{moves[i][1]:.1f}", int(maps[i].max()), f"{maps[i].mean():.2f}"])
    chosen = {id(e) for e in real}
    jsave(job.p("moments.json"), [dict(id=i, time=e["time"], first=e["a"], last=e["b"], gone=e["gone"], gone_frame=e.get("off"), box=e["norm"], strength=round(e["rank"], 2), show=e["show"], at=e["at"], undo_of=e.get("was"), kept=id(e) in chosen) for i, e in enumerate(ev)])
    jsave(job.p("frames.json"), dict(own=own_movement(maps, cuts, times, end), camera=[(round(p, 3), round(q, 3), w) for p, q, w in sorted([*camera_moves(cam, times, cuts, whole), *camera_hold(cam, times, cuts, end)])], decoded=T, packets=job.video["packets"], unique=len({m[2] for m in meta}), whole=picks, read=read, kept=len(keep), cuts=int(cuts.sum()), moments=len(ev), moments_kept=len(real), end=end, fps=round(fps, 3),
                                     decode_errors=sum(1 for _ in open(job.p("decode_errors.log")))))
    log(f"  {T} frames checked in {time.time() - t0:.1f}s: {int(cuts.sum())} cuts, {len(real)} sudden changes, {len(keep)} frames kept")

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

def same_look(a, b):
    d = cv2.absdiff(a, b); bl = cv2.resize(d, (a.shape[1] // 5, a.shape[0] // 5), interpolation=cv2.INTER_AREA).max(axis=2)
    return float(cv2.mean(bl)[0]) <= 3 and float(bl.max()) - 3 * float(np.median(bl)) <= 12


# ---------- stage: sheets ----------
def font(sz):
    try: return ImageFont.load_default(size=sz)
    except TypeError: return ImageFont.load_default()

def grid(p, aspect, W=1960, H=1500, bar=22):
    best = None
    for cols in range(1, p + 1):
        rows = math.ceil(p / cols)
        w = min((W - 6 * (cols + 1)) / cols, ((H - 6 * (rows + 1)) / rows - bar) * aspect)
        if best is None or w > best[0]: best = (w, cols, rows)
    return int(best[0]), best[1], best[2]

def draw_sheet(items, cols, w, h, path, bar=22):
    """items: (image path or PIL image, label, highlight, words spoken meanwhile). Pictures keep their shape inside the tile."""
    rows = math.ceil(len(items) / cols); cols = min(cols, len(items))
    im = Image.new("RGB", (cols * (w + 6) + 6, rows * (h + bar + 6) + 6), (24, 24, 24))
    d, f = ImageDraw.Draw(im), font(max(12, min(16, w // 18)))
    for i, (src, label, hot, *said) in enumerate(items):
        x, y = 6 + i % cols * (w + 6), 6 + i // cols * (h + bar + 6)
        t = (Image.open(src) if not isinstance(src, Image.Image) else src).convert("RGB"); k = min(w / t.width, h / t.height)
        t = t.resize((max(1, round(t.width * k)), max(1, round(t.height * k))), Image.LANCZOS)
        im.paste(t, (x + (w - t.width) // 2, y + bar + (h - t.height) // 2)); d.text((x + 3, y + 3), label, fill=(255, 205, 80) if hot else (235, 235, 235), font=f)
        if said and said[0]:                                                # in what is left of the label line
            at = x + 13 + d.textlength(label, font=f); room = x + w - at; q = said[0]
            while q and d.textlength(q + (" .." if q != said[0] else ""), font=f) > room: q = q.rpartition(" ")[0]
            if q: d.text((at, y + 3), q + (" .." if q != said[0] else ""), fill=(130, 200, 255), font=f)
    im.save(path, quality=90)

VOICES = [(120, 190, 255), (255, 170, 90), (140, 230, 140), (240, 140, 220), (240, 230, 110), (190, 170, 255)]

WHO = [(255, 90, 90), (90, 210, 255), (255, 215, 70), (120, 255, 120)]

def draw_trace(job, T, start, end, path, rows=3, dense=100, tall=1):
    """One picture of the whole stretch with time running to the right and nothing left out: an upright and a level line across the picture, where most
    moves, the same line of every frame side by side; enlarged lines through small spots that keep moving (A, B); then loudness, then who speaks."""
    t, S, parts, lanes = T["t"], T["strips"], T["parts"], json.loads(str(T["lanes"])); dur = max(.05, end - start); W, lane = 1900, LANE * tall; rows = min(rows, max(1, math.ceil(dur * dense / W))); step = float(np.median(np.diff(t))) if len(t) > 1 else dur; used = max(len(l) for l in lanes); lane = min(lane, (1500 // rows if rows > 2 else 620) // used * 9 // 10)
    pps = min(rows * W / dur, 8 / step); span = W / pps; snd = bool(job.info["audio"]); top = 18 + 66; h = top + used * (lane + 3) + (56 if snd else 6); f, small = font(13), font(11)
    im = Image.new("RGB", (max(260, min(W, math.ceil(dur * pps)) + 8), rows * h + 4), (24, 24, 24)); d = ImageDraw.Draw(im); a = job.info["audio"]; loud = None
    if a:
        x = load_pcm(job, a[0], start, end, 1)[0][:, 0]; n = SR // 100; x = x[:len(x) // n * n].reshape(-1, n)
        if len(x): loud = np.clip((20 * np.log10(np.sqrt((x ** 2).mean(1)) + 1e-6) + 60) / 55, 0, 1)
    talk = [(q["start"], q["end"], q["speaker"] or "") for A in (jload(job.p("audio.json")) or [])[:1] for q in A["speech"] if not q["unlikely"]]; names = sorted({w for *_, w in talk}); tick = next(k for k in (.1, .2, .5, 1, 2, 5, 10) if k * pps >= 60)
    for r in range(rows):
        s, y0 = start + r * span, 4 + r * h; e = min(end, s + span); w = round((e - s) * pps)
        if w < 1: break
        at = np.clip(np.searchsorted(t, s + (np.arange(w) + .5) / pps, side="right") - 1, 0, len(t) - 1); base = y0 + top + used * (lane + 3)
        for k in range(used): im.paste(Image.fromarray(S[k][at].transpose(1, 0, 2)).resize((w, lane), Image.BILINEAR), (4, y0 + top + k * (lane + 3)))
        if loud is not None:
            for i in range(w):
                z = loud[int((s - start + i / pps) * 100):max(int((s - start + i / pps) * 100) + 1, int((s - start + (i + 1) / pps) * 100))]
                if len(z): v = round(32 * float(z.max())); d.line((4 + i, base + 32 - v, 4 + i, base + 32), fill=(110, 200, 130))
        for p, q, who in talk:
            if q > s and p < e: c = VOICES[names.index(who) % len(VOICES)]; x0 = 4 + max(0, (p - s) * pps); d.rectangle((x0, base + 36, 4 + min(w, (q - s) * pps), base + 46), fill=c); d.text((x0 + 2, base + 34), who, fill=(0, 0, 0), font=small)
        for k in range(math.ceil(s / tick - 1e-6), int(e / tick + 1e-6) + 1):
            x = 4 + round((k * tick - s) * pps); d.line((x, y0 + 13, x, y0 + 18), fill=(255, 205, 80)); snd and d.line((x, base, x, base + 32), fill=(90, 90, 90)); d.text((x + 3, y0 + 1), ts(k * tick)[:-2 if tick < 1 else -4], fill=(255, 205, 80), font=f)
        ends = [*parts[1:], end]
        for i, p in enumerate(parts):                   # what each lane is, wherever a new one begins (and at the start of a row)
            if ends[i] <= s or p >= e: continue
            x0 = 4 + max(0, (p - s) * pps); x1 = 4 + min(w, (ends[i] - s) * pps); th = Image.fromarray(T[f"thumb{i}"]); g = ImageDraw.Draw(th); tw, hh = th.size
            if p > s: d.line((x0, y0 + 18, x0, base - 3), fill=(255, 60, 60), width=1)
            for l, (n, way, Y0, Y1, X0, X1, py, px) in enumerate(lanes[i]):
                g.line((X0 * tw, py * hh, X1 * tw, py * hh) if way == "level" else (px * tw, Y0 * hh, px * tw, Y1 * hh), fill=WHO[n], width=2)
                if x1 - x0 > 26: d.rectangle((x0 + 1, y0 + top + l * (lane + 3), x0 + (24 if x1 - x0 < 90 else 74), y0 + top + 13 + l * (lane + 3)), fill=(0, 0, 0)); d.text((x0 + 3, y0 + top + l * (lane + 3)), ("up", "across", "A", "B")[n] + ((" x" + str(round(1 / max(.05, (Y1 - Y0) if way == "upright" else (X1 - X0)), 1)) + (" across" if way == "level" else " up")) if n > 1 and x1 - x0 >= 90 else ""), fill=WHO[n], font=small)
            if x1 - x0 > tw * .6: im.paste(th.crop((0, 0, min(tw, int(x1 - x0) - 2), hh)), (int(x0) + 1, y0 + 19))
    im.save(path, quality=88); return round(pps)

def frame_at(job, n): return Image.open(job.p("keep", f"f{n:07d}.jpg")).convert("RGB")

def close_up(im, box):
    """Crop around a region with enough surroundings to recognise it."""
    W, H = im.size; x0, y0, x1, y1 = box[0] * W, box[1] * H, box[2] * W, box[3] * H; short = min(W, H)
    w, h = max((x1 - x0) * 1.35, short * .26), max((y1 - y0) * 1.35, short * .2); w, h = min(max(w, h * .9), W), min(max(h, w * .55), H)
    cx, cy = min(max((x0 + x1) / 2, w / 2), W - w / 2), min(max((y0 + y1) / 2, h / 2), H - h / 2)
    return im.crop((int(cx - w / 2), int(cy - h / 2), int(cx + w / 2), int(cy + h / 2)))

def spoken(job):
    """What is said from one picture to the next, for its label: talk(start, end)."""
    L = sorted((w[1], S["speaker"] or "", w[0], S.get("background")) for T in jload(job.p("audio.json")) or [] for S in T["speech"] if not S["unlikely"] for w in S["words"])
    def talk(a, b):
        out, who = [], None
        for t, sp, w, bg in L:
            if a <= t < b and not bg: out += ([f"{sp}:"] if sp and sp != who else []) + [w]; who = sp
        return " ".join(out)
    return talk

def stage_sheets(job, a):
    if not job.video: return
    fr = job.frames(); fi = jload(job.p("frames.json")); times = [f["t"] for f in fr]; asp = job.video["width"] / job.video["height"]
    shot, shot_of = 1, []
    for f in fr: shot += f["cut"]; shot_of.append(shot)
    # whole frames, leaving out ones that look the same as the one before
    small = {}; whole = []
    for n in fi["whole"]:
        im = np.asarray(frame_at(job, n).resize((max(20, round(640 * min(1, asp) / 5) * 5), max(20, round(640 * min(1, 1 / asp) / 5) * 5)), Image.BILINEAR))
        if whole and same_look(im, small[whole[-1]]): continue
        small[n] = im; whole.append(n)
    shutil.rmtree(job.p("sheets"), ignore_errors=True); job.p("sheets").mkdir(); views, index = [], []
    def lay(items, name, per, aspect):
        w, cols, _ = grid(min(per, max(len(items), 1)), aspect); w = min(w, 640); h = max(1, round(w / aspect))
        for s in range(0, len(items), per):
            part, nm = items[s:s + per], f"{name}_{s // per + 1:02d}"
            draw_sheet([(i[0]() if callable(i[0]) else i[0], i[1], i[2], *i[5:]) for i in part], cols, w, h, job.p("sheets", nm + ".jpg"))
            index.append(dict(sheet=nm, start=times[part[0][3]], end=times[part[-1][3]], frames=[i[3] for i in part]))
            for i in part: views.append(dict(frame=i[3], box=i[4], sheet=nm))
        return w
    tile = min(640, grid(min(20, len(whole)), asp)[0])
    # Sudden changes the whole frames do not already show clearly get a close-up. A whole frame that is only there to fill time first
    # slides a little to land on one, which costs no extra picture.
    seen, extra, read = set(whole), [], 0; lines = (jload(job.p("text.json")) or {}).get("lines", [])
    M_ = jload(job.p("moments.json")); M = [m for m in M_ if m["kept"]]
    free = {n for n in whole[1:-1] if not fr[n]["cut"] and not fr[n + 1]["cut"]}
    sides = lambda m: ((m["box"][2] - m["box"][0]) * tile, (m["box"][3] - m["box"][1]) * tile / asp)
    shows = lambda m: seen & set(m["show"]) if m["last"] > m["first"] else {n for n in whole if m["first"] <= n < (m["gone_frame"] or m["last"] + max(2, fi["fps"]))}
    mark = {}
    def slide(ms):
        for m in sorted(ms, key=lambda m: -m["strength"]):
            if shows(m): free.difference_update(shows(m)); continue
            best = min(((abs(n - q), i, q) for q in m["show"] if job.p("keep", f"f{q:07d}.jpg").exists() for i in range(1, len(whole) - 1) if (n := whole[i]) in free and whole[i - 1] < q < whole[i + 1] and shot_of[q] == shot_of[n]
                         and abs(n - q) <= .5 * (whole[i + 1] - whole[i - 1])), default=None)
            if best: free.discard(whole[best[1]]); seen.discard(whole[best[1]]); whole[best[1]] = best[2]; seen.add(best[2]); mark[best[2]] = f" m{m['id']}"
    slide([m for m in M if m["strength"] >= .8 and max(sides(m)) >= 70])
    for m in M:
        big = max(sides(m)); b = m["box"]
        if shows(m) and big >= 70: continue
        if any(L["score"] > .93 and L["frames"][0] <= m["show"][-1] <= L["frames"][1] and covers(b, L["box"]) > .5 and covers([L["box"][0] - .04, L["box"][1] - .03, L["box"][2] + .04, L["box"][3] + .03], b) > .6 for L in lines): read += 1; continue
        if m["undo_of"] is not None and M_[m["undo_of"]]["strength"] >= .8: continue        # its appearance is pictured; "for 12f" says when it went
        extra.append(dict(m, rank=m["strength"], norm=m["box"]))
    pick = pick_closeups(extra, len(whole), whole); done = {m["id"] for m in pick}
    slide([m for m in extra if m["id"] not in done and m["strength"] >= .6 and min(sides(m)) >= 16])
    items = []; until = lambda i: times[whole[i + 1]] if i + 1 < len(whole) else fi["end"]; talk = spoken(job)
    for i, n in enumerate(whole):
        hold = until(i) - times[n]
        items.append((job.p("keep", f"f{n:07d}.jpg"), f"{ts(times[n])} s{shot_of[n]}" + (" CUT" if fr[n]["cut"] else "") + (f" +{hold:.1f}s" if hold >= 1.5 else "") + mark.get(n, ""), fr[n]["cut"], n, None, talk(times[n], until(i))))
    lay(items, "frames", 20, asp)
    items = []
    for m in sorted(pick, key=lambda m: m["first"]):
        dur = (m["gone_frame"] - m["first"]) if m["gone_frame"] else None
        for j, n in enumerate(m["show"]):
            note = (f" for {dur}f" if dur and dur <= 2 * fi["fps"] else "") if len(m["show"]) == 1 else (" before", " after")[j] if len(m["show"]) == 2 and m["last"] - m["first"] < 3 else f" {j + 1}/{len(m['show'])}"
            items.append(((lambda n=n, m=m: close_up(frame_at(job, n), m["box"])), f"{ts(times[n])}{note} m{m['id']}", dur is not None and dur <= 6, n, m["box"]))
    if items: lay(items, "closeups", 30, 1.25)
    if fi["end"] >= 1 and job.p("trace.npz").exists():
        try: draw_trace(job, np.load(job.p("trace.npz")), 0.0, fi["end"], job.p("sheets", "trace.jpg")); index.append(dict(sheet="trace", start=0.0, end=fi["end"], frames=[]))
        except Exception as e: log(f"  no motion trace: {type(e).__name__}: {e}")                    # an extra; never worth losing the run for
    jsave(job.p("sheets.json"), index); jsave(job.p("views.json"), views)
    fi.update(whole_shown=len(whole), closeups=len(items), moments_not_pictured=sum(m["strength"] >= .8 and m["id"] not in done and not shows(m) for m in extra), moments_read=read); jsave(job.p("frames.json"), fi)
    if job.p("review.json").exists(): job.p("review.json").unlink()     # notes belong to the sheets they were made from
    log(f"  {len(index)} sheet(s): {len(whole)} whole frames, {len(items)} close-ups")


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

SHARE = 1.0
def threads(): return max(1, round((os.cpu_count() or 1) * SHARE))

def mel_bank(n=128, coarse=False):
    """Slaney mel filters for 512-point spectra of 16 kHz sound; `coarse` rounds them the way one of the models was trained."""
    lo, step = 15.0, math.log(6.4) / 27; hz = lambda m: np.where(m < lo, m * 200 / 3, 1000 * np.exp((m - lo) * step)); p = hz(np.linspace(0, lo + math.log(8) / step, n + 2)); f, d = np.arange(257) * SR / 512, np.diff(p)
    b = np.maximum(0, np.minimum((f - p[:-2, None]) / d[:-1, None], (p[2:, None] - f) / d[1:, None])) * (2 / (p[2:] - p[:-2]))[:, None]; return bf16(b) if coarse else b

def bf16(x): b = np.asarray(x, np.float32).view(np.uint32); return ((b + 0x7FFF + ((b >> 16) & 1)) & 0xFFFF0000).astype(np.uint32).view(np.float32)

def log_mel(x, coarse=False):
    """[10 ms, 128 bands]"""
    w = np.zeros(512); h = .5 - .5 * np.cos(2 * np.pi * np.arange(400) / 399); w[56:456] = bf16(h) if coarse else h; y = np.pad(np.append(x[:1], x[1:] - .97 * x[:-1]), 256); B_, out = mel_bank(coarse=coarse).T, []; V = np.lib.stride_tricks.sliding_window_view(y, 512)[::160]
    for i in range(0, len(V), 2000): out.append(np.log(np.abs(np.fft.rfft(V[i:i + 2000] * w, axis=1)) ** 2 @ B_ + 2.0 ** -24))
    return np.concatenate(out).astype(np.float32)

class Reader:
    """A second speech engine of a different kind (Cohere Transcribe 2 nano). It gets more words right than the first but gives no times."""
    DIR = "cohere-transcribe-2.0-nano-int8"
    @classmethod
    def there(c): return all((MODELS / c.DIR / n).exists() for n in ("cohere-encoder.int8.onnx", "cohere-decoder.int8.onnx", "tokens.txt"))
    def __init__(self):
        import onnxruntime as ort
        o = ort.SessionOptions(); o.intra_op_num_threads = threads(); o.log_severity_level = 3; d = MODELS / self.DIR; self.enc, self.dec = (ort.InferenceSession(str(d / f"cohere-{n}.int8.onnx"), o) for n in ("encoder", "decoder"))
        self.tok = {int(i): t for t, i in (l.rsplit(" ", 1) for l in (d / "tokens.txt").read_text(encoding="utf-8").split("\n") if l)}; ids = {t: i for i, t in self.tok.items()}
        self.start = [ids[t] for t in ("\u2581", "<|startofcontext|>", "<|startoftranscript|>", "<|pnc|>", "<|verbatim|>", "<|en|>")]; self.shape = tuple(v if isinstance(v, int) else 1 for v in self.dec.get_inputs()[1].shape)
    def __call__(self, x):
        """[(word, log-probability of its weakest part)]"""
        F = log_mel(x); m = ((F - F.mean(0)) / (F.std(0, ddof=1) + 1e-5)).T[None]; ck, cv = self.enc.run(None, {"mel": m}); k = v = np.zeros(self.shape, np.float32); t, at, out = self.start, 0, []
        for _ in range(max(32, int(m.shape[2] / 100 * 12))):
            z, k, v = self.dec.run(None, dict(tokens=np.array([t]), in_n_layer_self_k_cache=k, in_n_layer_self_v_cache=v, n_layer_cross_k=ck, n_layer_cross_v=cv, offset=np.array(at))); at += len(t); z = z[0, -1]; i = int(z.argmax())
            if i == 3: break
            z = z - z.max(); out.append((i, -float(np.log(np.exp(z).sum())))); t = [i]
            if len(out) > 24 and [a for a, _ in out[-8:]] == [a for a, _ in out[-16:-8]] == [a for a, _ in out[-24:-16]]: return []       # stuck in a loop
        words = []
        for i, q in out:
            c = self.tok[i]
            if c.startswith("<|"): continue
            c = bytes([int(c[3:5], 16)]) if re.fullmatch(r"<0x[0-9A-F]{2}>", c) else c.replace("\u2581", " ").encode()
            if c.startswith(b" ") or not words: words.append([c.strip(), q])
            else: words[-1] = [words[-1][0] + c, min(words[-1][1], q)]
        return [(w.decode("utf-8", "replace"), q) for w, q in words if w]

def second_opinion(R, x, W, s, e, voiced=lambda t: True):
    """The words between s and e as the second engine reads them, with the times of the first. Where they differ, the word that lost is kept
    as the alternative (last item): [word, start, end, confidence, doubtful, alternative]."""
    H = R(np.concatenate([x[int(s * SR):int(e * SR)], np.zeros(SR // 4, np.float32)])); out = []; A = [bare(w[0]) for w in W]
    if not H: return [[*w[:5], None] for w in W]
    for op, a, b, c, d in difflib.SequenceMatcher(None, A, [bare(w) for w, _ in H], autojunk=False).get_opcodes():
        X, Y = W[a:b], H[c:d]
        if op == "equal": out += [[h, *w[1:3], max(w[3], q), False, None] for w, (h, q) in zip(X, Y)]; continue
        if op == "delete": out += [[*w[:4], w[3] < -.03, None] for w in X if w[3] > -.1]; continue        # only the first engine heard it
        p, q = (X[0][1], X[-1][2]) if X else (W[a - 1][2] if a else s, W[a][1] if a < len(W) else e); q = max(q, p + .05)
        if not X:                                       # only the second one: there must be a voice, and time enough to say it
            t = [v for v in np.arange(p, q, .1) if voiced(v)]
            if min(z for _, z in Y) < -1.2 and len(Y) > 1 or a and a < len(W) and q - p < .04 * len(Y) or len(t) * .1 < .06 * len(Y): continue
            p, q = (t[0], min(q, t[-1] + .1)); q = min(q, p + .45 * len(Y))
        n = [len(w) + 1 for w, _ in Y]; at = p + (q - p) * np.cumsum([0] + n) / sum(n); alt = " ".join(w[0] for w in X)
        same = bare(alt.replace(" ", "")) == bare("".join(w for w, _ in Y)) if X else False
        out += [[w, float(at[i]), float(at[i + 1]), z, not same and z < -.7, alt if i == 0 and X and not same else None] for i, (w, z) in enumerate(Y)]
    return out

class Listener:
    """English speech engine. Any single pass can silently skip a sentence depending on where the sound is cut, so everything is
    heard twice with different cuts, disagreements are heard a third time, and voices without words are heard again."""
    def __init__(self):
        import sherpa_onnx as so
        d = MODELS / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"; f = lambda n: str(d / n)
        self.rec = so.OfflineRecognizer.from_transducer(f("encoder.int8.onnx"), f("decoder.int8.onnx"), f("joiner.int8.onnx"), f("tokens.txt"), num_threads=threads(), model_type="nemo_transducer")
        self.sep = None; self.seconds = 0.0; self.reader = Reader() if Reader.there() else None

    def words(self, x, s, e):
        """[word, start, end, confidence] heard between s and e seconds. Confidence is the weakest log-probability in the word."""
        a, b = max(0, int(s * SR)), min(len(x), int(e * SR))
        if b - a < SR // 10: return []
        st = self.rec.create_stream(); st.accept_waveform(SR, np.concatenate([x[a:b], np.zeros(SR // 4, np.float32)])); self.rec.decode_stream(st); r = st.result; out = []; self.seconds += (b - a) / SR
        for t, u, p, d in zip(r.tokens, r.timestamps, r.ys_log_probs, r.durations):
            u += a / SR
            if t.startswith(" ") or not out: out.append([t.strip(), u, u + d, p])
            else: w = out[-1]; w[0] += t; w[2] = u + d; w[3] = min(w[3], p)
        for w in out: w[2] = min(w[2], w[1] + .2 + .085 * len(w[0]))         # the engine stretches a phrase's last word over the silence after it
        return [w for w in out if w[0]]

    def split(self, x, s, e):
        """Two voices talking at once, pulled apart; each comes back at the loudness it has in the mixture."""
        if self.sep is None:
            import onnxruntime as ort
            o = ort.SessionOptions(); o.intra_op_num_threads = threads(); self.sep = ort.InferenceSession(str(MODELS / "convtasnet_sepnoisy_16k.onnx"), o)
        c = x[int(s * SR):int(e * SR)]; k = .1 / (float(np.sqrt(np.mean(c ** 2))) + 1e-6); out = []
        for v in self.sep.run(None, {"mixture": (c * k)[None].astype(np.float32)})[0][0]:
            v = v[:len(c)]; c_ = c[:len(v)]; out.append((v * float(np.dot(v, c_) / (np.dot(v, v) + 1e-9))).astype(np.float32))
        return out

bare = lambda w: re.sub(r"[^\w']", "", w.lower())           # a word without case and punctuation

def quiet_cuts(x, size):
    """Pieces of about `size` seconds, cut at the quietest points."""
    e = np.convolve(x ** 2, np.ones(4800, np.float32) / 4800, "same"); out, a = [], 0
    while len(x) - a > size * SR * 1.3:
        lo, hi = int(a + size * SR * .7), int(a + size * SR * 1.3); c = lo + int(np.argmin(e[lo:hi])); out.append((a / SR, c / SR)); a = c
    return out + [(a / SR, len(x) / SR)]

def reconcile(A, B, again, lax=lambda t: False):
    """Join two hearings of the same sound. `again(start, end)` listens once more where they differ."""
    out, sure = [], lambda ws: sum(w[3] for w in ws) / len(ws)
    for op, a, b, c, d in difflib.SequenceMatcher(None, [bare(w[0]) for w in A], [bare(w[0]) for w in B], autojunk=False).get_opcodes():
        X, Y = A[a:b], B[c:d]
        if op == "equal": out += [[*x[:3], max(x[3], y[3]), False] for x, y in zip(X, Y)]; continue
        Z = X + Y; third = again(min(w[1] for w in Z), max(w[2] for w in Z)); T = [bare(w[0]) for w in third]
        def backed(ws):                                 # which of these words the third hearing also has, at about the same time
            hit = set()
            for m in difflib.SequenceMatcher(None, [bare(w[0]) for w in ws], T, autojunk=False).get_matching_blocks(): hit |= {m.a + k for k in range(m.size) if abs(ws[m.a + k][1] - third[m.b + k][1]) < .6}
            return [k in hit for k in range(len(ws))]
        def take(ws, ok): return [[*w, not o and w[3] < -.35] for w, o in zip(ws, ok) if o or w[3] > -1.2]
        bx, by = backed(X), backed(Y)
        if not X or not Y:                              # heard in one pass only: needs the third hearing, or a whole confident phrase
            ok = [o or w[3] > -1.2 and lax(w[1]) for w, o in zip(Z, bx or by)]; echo = lambda w: any(bare(o[0]) == bare(w[0]) and 0 < abs(o[1] - w[1]) < .7 for o in A + B if o is not w and o not in Z)
            out += [[*w, False] for w, o in zip(Z, ok) if o and not echo(w)] if any(ok) or len(Z) < 3 else [[*w, True] for w in Z if w[3] > -.3]; continue
        if X[-1][2] <= Y[0][1] - .3 or Y[-1][2] <= X[0][1] - .3: out += take(X, bx) + take(Y, by); continue      # different moments, not rivals
        rx, ry = sum(bx) - .5 * len(X), sum(by) - .5 * len(Y); first = rx > ry if rx != ry else sure(X) >= sure(Y)
        pick, ok = (X, bx) if first else (Y, by); out += [[*w, not o and w[3] < -.35] for w, o in zip(pick, ok)]
    return sorted(out, key=lambda w: w[1])

def overlaps(who, dur):
    """Stretches where two people talk at once, with room around them, as [start, end]."""
    both, win = [], []
    for i, (s, e, a) in enumerate(who or []):
        for p, q, b in who[i + 1:]:
            if a != b and min(e, q) - max(s, p) > .2: both.append((max(s, p), min(e, q)))
    for s, e in sorted(both):
        s, e = max(0, s - 2), min(dur, e + 2)
        if win and s <= win[-1][1] and max(e, win[-1][1]) - win[-1][0] <= 20: win[-1][1] = max(win[-1][1], e)
        else: win.append([max(s, win[-1][1] - 2) if win else s, e])
    return win

def voice_at(who, s, e, prefer=None):
    have = {}
    for p, q, sp in who or []: have[sp] = have.get(sp, 0) + max(0, min(e, q + .15) - max(s, p - .15))
    have = {k: v for k, v in have.items() if v > 0}
    if have: return prefer if prefer in have else max(have, key=have.get)
    d = min(((max(p - e, s - q), sp) for p, q, sp in who or []), default=(9, None)); return d[1] if d[0] < 1 else None

def apart(L, x, s, e, who):
    """Words of two people talking at once, each voice transcribed on its own."""
    R = L.reader; V = L.split(x, s, e); level_ = lambda v: float(np.percentile(np.sqrt(np.convolve(v ** 2, np.ones(1600, np.float32) / 1600, "same")[::800]), 90)); top = [level_(v) for v in V]; loud = lambda v, a, b: float(np.sqrt(np.mean(v[int(a * SR):max(int(b * SR), int(a * SR) + 800)] ** 2) + 1e-12)); S = []
    for k, v in enumerate(V):
        z = [w for p, q in quiet_cuts(v, 7) for w in L.words(v, p, q)]; ph = []
        if R and z: z = [[*w[:4], w[5]] for w in second_opinion(R, v, [[*w[:4], False] for w in z], 0, len(v) / SR, lambda t: loud(v, t, t + .1) > .3 * top[k] and loud(v, t, t + .1) > loud(V[1 - k], t, t + .1))]
        for w in z:
            if w[3] < -1.5 or loud(v, w[1], w[2] + .15) < (.03 if w[3] > -.3 else .1) * loud(V[1 - k], w[1], w[2] + .15): continue
            if ph and w[1] - ph[-1][-1][2] < .4: ph[-1].append(w)
            else: ph.append([w])
        S.append(ph)
    def leak(k, g):                                     # the same phrase, more faintly, in the other voice
        o = [w for h in S[1 - k] for w in h if g[0][1] - .5 < w[1] < g[-1][1] + .5]; same = sum(any(bare(a[0]) == bare(w[0]) and abs(a[1] - w[1]) < .35 for a in o) for w in g)
        return same > .6 * len(g) and loud(V[k], g[0][1], g[-1][2]) < loud(V[1 - k], g[0][1], g[-1][2])
    S = [[g for g in S[k] if not leak(k, g)] for k in (0, 1)]; out, given = [], []
    share = lambda g: {sp: sum(max(0, min(w[2] + s, q) - max(w[1] + s, p)) for w in g for p, q, z in who if z == sp) for sp in {z for _, _, z in who}}
    faint = {id(g) for k in (0, 1) for g in S[k] if loud(V[k], g[0][1], g[-1][2]) < .28 * top[1 - k] and sum(w[3] for w in g) / len(g) < -.2}
    for g in sorted(S[0] + S[1], key=lambda g: -len(g)):     # name each phrase; two phrases at the same moment cannot be the same person
        h = {k: v for k, v in share(g).items() if v > 0}; busy = {sp for a, b, sp in given if min(b, g[-1][2]) - max(a, g[0][1]) > .3}; h = {k: v for k, v in h.items() if k not in busy} or h
        sp = max(h, key=h.get) if h else None; given.append((g[0][1], g[-1][2], sp)); out += [[w[0], w[1] + s, w[2] + s, w[3], w[3] < -.6, sp, id(g) in faint, *w[4:5]] for w in g]
    return sorted(out, key=lambda w: w[1])

TWICE = False

def transcribe(L, x, regions, who):
    """All words as [word, start, end, confidence, doubtful, speaker, faint background voice]."""
    dur = len(x) / SR; win = overlaps(who, dur) if (MODELS / "convtasnet_sepnoisy_16k.onnx").exists() else []; past = []
    def again(s, e):
        for p, q, W in past:
            if p <= s - 1 and e + 1 <= q: return [w for w in W if s - 1.5 <= w[1] <= e + 1.5]
        p, q = max(0, s - 2.2), min(dur, e + 4); W = L.words(x, p, q); past.append((p, q, W)); return W
    loud = bursts(x)
    def silent(W):                                      # a voice with no words: only where there is a distinct sound, because in plain pauses the engine invents words
        out = []
        for s, e in regions:
            t = s
            for w in [w for w in W if w[2] > s and w[1] < e] + [[0, e, e]]:
                if w[1] - t > .9 and not any(p <= t and w[1] <= q for p, q in win):
                    b = [(max(p, t), min(q, w[1])) for p, q in loud if p < w[1] and q > t]
                    if sum(q - p for p, q in b) > max(.4, .4 * (w[1] - t)): out.append((b[0][0], b[-1][1]))
                t = max(t, w[2])
        return out
    A = sorted((w for s, e in regions for w in L.words(x, max(0, s - .2), e + .2)), key=lambda w: w[1]); B, missing = [], silent(A)
    for s, e in quiet_cuts(x, 15):                      # a second hearing with other cuts, for every stretch that is not clear-cut
        near_ = [w for w in A if s <= (w[1] + w[2]) / 2 < e]
        B += L.words(x, s, e) if TWICE or not L.reader and any(w[3] < -.5 for w in near_) or any(p < e and q > s for p, q in missing) or any(p < e and q > s for p, q in win) else [w[:] for w in near_]      # (with a second engine, doubtful words are its business)
    crammed = lambda k: (r := W[max(0, k - 2):k + 3]) and len(r) > 3 and r[-1][1] - r[0][1] < .075 * len(r); voiced = lambda w: any(s - .2 <= w[1] <= e + .1 for s, e in regions)
    W = reconcile(A, sorted(B, key=lambda w: w[1]), again, lambda t: any(p < t < q for p, q in win)); W = [w for k, w in enumerate(W) if not (w[4] and (crammed(k) or not voiced(w)))]        # several words in no time at all, or in silence, are an echo of the engine
    gaps = silent(W)
    for s, e in gaps:                                   # different cuts each time, because the cut is what makes the engine skip
        def inside(ws): return [w for w in ws if s - .1 <= (w[1] + w[2]) / 2 <= e + .1]
        def tries():
            yield x, s - .3, e + .3
            yield x, s - 2.5, e + 1.5
            even = level(x[int(max(0, s - 5) * SR):int((e + 5) * SR)]); pad = np.zeros(int(max(0, s - 5) * SR), np.float32); even = np.concatenate([pad, even])
            yield even, s - 1, e + 1
            if e - s > 5: yield x, s - .2, (s + e) / 2 + .5; yield x, (s + e) / 2 - .5, e + .2
        got = []
        for v, a, b in tries():
            new = [w for w in inside(L.words(v, max(0, a), min(dur, b))) if w[3] > -1.2 and not any(abs(w[1] - o[1]) < .25 for o in got)]; got += new
            if sum(w[2] - w[1] for w in got) > .45 * (e - s): break
        ok = len(got) >= 3 or any(w[3] > -.1 for w in got); W += [[*w, w[3] < -.35] for w in got] if ok else []
    W.sort(key=lambda w: w[1]); last = None
    if L.reader:                                        # the second engine reads every stretch of speech, in pieces of up to 24 s cut at pauses
        P = []
        def cover(L):                                   # stretches joined up to 24 s; one is never cut in the middle of a sentence just to fill a piece
            Q = []
            for s, e in sorted(L):
                if Q and s - Q[-1][1] < 1.2 and max(e, Q[-1][1]) - Q[-1][0] <= 24: Q[-1][1] = max(e, Q[-1][1])
                elif not Q or e > Q[-1][1]: Q.append([max(s, Q[-1][1]) if Q else s, e])
            return Q
        P = cover((max(0, s - .3), min(dur, e + .3)) for s, e in regions); mid_ = lambda w: (w[1] + w[2]) / 2
        P = sorted(P + cover((max(0, w[1] - .3), min(dur, w[2] + .3)) for w in W if not any(s <= mid_(w) < e for s, e in P)))       # words found where no voice was detected
        P = [(s + a, s + b) for s, e in P for a, b in (quiet_cuts(x[int(s * SR):int(e * SR)], 18) if e - s > 24 else [(0, e - s)])]; got = []
        for k, (s, e) in enumerate(P):
            if e - s < .15: continue
            got += second_opinion(L.reader, x, [w[:5] for w in W if s <= mid_(w) < e], s, e, lambda t: any(a - .1 <= t <= b + .1 for a, b in regions))
        W = sorted(got + [[*w[:5], None] for w in W if not any(s <= mid_(w) < e for s, e in P)], key=lambda w: w[1])
    W = [(w + [None])[:6] for w in W]
    for w in W: alt = w.pop(); last = voice_at(who, w[1], w[2], last); w += [last, False, alt]
    for s, e in win:
        def cut(lo, hi, edge):                          # change over at the longest pause near the edge of the stretch
            if edge: return hi if lo else lo
            t = [lo] + [v for w in W if w[2] > lo and w[1] < hi for v in (max(lo, w[1]), min(hi, w[2]))] + [hi]; g = max(range(0, len(t), 2), key=lambda k: t[k + 1] - t[k]); return (t[g] + t[g + 1]) / 2
        a, b = cut(s, s + .9, s <= 0), cut(e - .9, e, e >= dur); a, b = (0 if s <= 0 else a), (dur + 1 if e >= dur else b); mid = lambda w: (w[1] + w[2]) / 2
        z = [w for w in apart(L, x, s, e, who) if a <= mid(w) < b]
        def known(w):                                   # the separated voices have this word already, perhaps spelled a little differently
            return any(abs(o[1] - w[1]) < .6 and bare(o[0]) == bare(w[0]) or abs(o[1] - w[1]) < .3 and difflib.SequenceMatcher(None, bare(o[0]), bare(w[0])).ratio() >= .5 for o in z)
        left = [w for w in W if a <= mid(w) < b and w[3] > -.3 and not w[4] and not known(w)]
        W = sorted([w for w in W if not a <= mid(w) < b] + z + left, key=lambda w: w[1])
    return W, win

def to_lines(W):
    """Words to readable lines: a new line at a pause, the end of a sentence, or a change of voice."""
    out = []; open_ = {}
    for w in W:
        L = open_.get((w[5], w[6]))
        if L and w[1] - L[-1][2] < .7 and not (re.search(r"[.?!]$", L[-1][0]) and len(L) > 3) and len(L) < 40 and not (out and out[-1] is not L and out[-1][0][1] > L[-1][2]): L.append(w)
        else: open_[w[5], w[6]] = L = [w]; out.append(L)
    return sorted(out, key=lambda L: L[0][1])

def vad_segments(x):
    import sherpa_onnx as so
    c = so.VadModelConfig(); c.sample_rate = SR
    c.silero_vad = so.SileroVadModelConfig(model=str(MODELS / "silero_vad.onnx"), threshold=0.35, min_silence_duration=0.35, min_speech_duration=0.1, window_size=512, max_speech_duration=20)
    v = so.VoiceActivityDetector(c, buffer_size_in_seconds=60); out = []
    def drain():
        while not v.empty():
            out.append((v.front.start / SR, (v.front.start + len(v.front.samples)) / SR)); v.pop()
    for i in range(0, len(x), 512): v.accept_waveform(np.pad(x[i:i + 512], (0, max(0, 512 - len(x[i:i + 512]))))); drain()
    v.flush(); drain()
    m = []
    for s, e in out:            # join close neighbours so the recogniser has context
        if m and s - m[-1][1] < 1.0 and e - m[-1][0] <= 21: m[-1] = (m[-1][0], e)
        else: m.append((s, e))
    return m

def level(x):
    """Even out loudness second by second (at most +30 dB, and never lifting near-silence)."""
    n = len(x) // SR + 1; r = np.array([np.sqrt(np.mean(x[i * SR:(i + 1) * SR] ** 2)) if len(x[i * SR:(i + 1) * SR]) else 0 for i in range(n)])
    g = np.where(r > 1e-4, np.clip(0.07 / np.maximum(r, 1e-6), 1, 31), 1.0)
    return np.clip(x * np.interp(np.arange(len(x)) / SR, np.arange(n) + .5, g), -1, 1).astype(np.float32)

def bursts(x):
    """Distinct sounds: stretches that rise clearly above what surrounds them, as (start, end) in seconds."""
    e = 20 * np.log10(np.sqrt(np.convolve(x ** 2, np.ones(480, np.float32) / 480, "same")[::160]) + 1e-6); n = len(e); g = np.arange(0, n, 20)
    floor = np.interp(np.arange(n), g, [np.percentile(e[max(0, i - 300):i + 300], 15) for i in g]); out = []
    for i in np.flatnonzero(e > np.maximum(floor + 9, -62)):
        if out and i - out[-1][1] <= 30: out[-1][1] = int(i)
        else: out.append([int(i), int(i)])
    return [(a / 100, (b + 1) / 100) for a, b in out if b - a >= 5]

def tag_sounds(x, dur):
    """rows: what each second sounds like in context. events: [start, end, [(label, confidence)...]] for each distinct sound."""
    import sherpa_onnx as so
    d = next((p for p in (MODELS / f"sherpa-onnx-ced-{m}-audio-tagging-2024-04-19" for m in ("base", "small")) if (p / "model.int8.onnx").exists()), None)
    if not d: return None
    t = so.AudioTagging(so.AudioTaggingConfig(model=so.AudioTaggingModelConfig(ced=str(d / "model.int8.onnx"), num_threads=threads()), labels=str(d / "class_labels_indices.csv"), top_k=12))
    def tag(w): s = t.create_stream(); s.accept_waveform(SR, w); return {e.name: round(float(e.prob), 3) for e in t.compute(s) if e.prob >= .03}
    rows = []
    for k in range(max(1, math.ceil(dur - .5))):
        w = x[max(0, int((k - 1.5) * SR)):int((k + 2.5) * SR)]; here = x[k * SR:(k + 1) * SR]
        db = 20 * math.log10(float(np.sqrt(np.mean(here ** 2))) + 1e-9) if len(here) else -120
        rows.append((k, db, {} if 20 * math.log10(float(np.abs(w).max()) + 1e-9) < -70 else tag(np.pad(w, (0, max(0, 4 * SR - len(w)))))))
    B, ev = bursts(x), []
    even = lambda w: w * min(30, .07 / (float(np.sqrt(np.mean(w ** 2))) + 1e-9)); guess = {}
    for a, b in B:                                      # each sound alone, evened out, then weighed together with its surroundings
        w = x[int(max(0, a - .05) * SR):int(min(b + .05, a + 6) * SR)]; w = even(w); z = tag(np.pad(w, (0, max(0, 2 * SR - len(w)))))
        near_ = [r[2] for r in rows if min(r[0] + 2.5, b) - max(r[0] - 1.5, a) >= .6 * min(b - a, 4)]; c = {n: max(q.get(n, 0) for q in near_) for n in set().union(*near_)} if near_ else {}
        L = [(n, round(max(z.get(n, 0), c.get(n, 0) if z.get(n, 0) >= .05 else 0), 2)) for n in set(z) | set(c) if z.get(n, 0) >= .3 or z.get(n, 0) >= .05 and c.get(n, 0) >= .5 or z.get(n, 0) >= .08 and z.get(n, 0) + c.get(n, 0) >= .45]
        ev.append([a, b, sorted(L, key=lambda v: -v[1])])
        if not L: guess[a] = [n for n, p in sorted(z.items(), key=lambda v: -v[1])[:2] if p >= .05]
        if b - a > 3.2 and voice_p(L) < .5:             # a long stretch may be several sounds back to back
            k = round((b - a) / 1.5); named = {n for n, _ in L}
            for i in range(k):
                p, q = a + (b - a) * i / k, a + (b - a) * (i + 1) / k; new = [(n, v) for n, v in tag(np.pad(even(x[int(p * SR):int(q * SR)]), (0, max(0, 2 * SR - int(q * SR) + int(p * SR))))).items() if v >= .4 and n not in named and n not in VOICE]
                if new and ev[-1][2] and ev[-1][2][0][0] in {n for n, _ in new} and ev[-1][1] > p - .1: ev[-1][1] = q
                elif new: ev.append([p, q, sorted(new, key=lambda v: -v[1])])
    live = {}
    for k, _, z in rows:                                # steady or masked sounds that are not distinct bursts: music, rain, engines under speech
        for n, p in z.items():
            if p < .5 or any(a - .5 < k + 1 and b + .5 > k and any(m == n for m, _ in L) for a, b, L in ev): continue
            if n in live and k <= live[n][1]: live[n][1] = k + 1; live[n][2][0] = (n, max(p, live[n][2][0][1]))
            elif n not in VOICE: live[n] = [k, k + 1, [(n, p)]]; ev.append(live[n])
    return dict(rows=rows, events=sorted(ev, key=lambda v: v[0]), guess=guess)

VOICE = {"Speech", "Male speech, man speaking", "Female speech, woman speaking", "Child speech, kid speaking", "Conversation", "Narration, monologue",
         "Singing", "Male singing", "Female singing", "Child singing", "Rapping", "Choir", "Whispering", "Shout", "Yell", "Chant", "Speech synthesizer", "Babbling"}

def voice_p(z): return max([p for n, p in z if n in VOICE] or [0.0])

class Voices:
    """NVIDIA Nemotron-3 Diarization (streaming Sortformer): how likely each of up to 8 people is speaking, every 10 ms."""
    FILE = "nemotron-3-diarization.onnx"; N, CACHE, FIFO, CHUNK, RIGHT, MOVE = 8, 264, 40, 340, 40, 300
    def __init__(self):
        import onnxruntime as ort
        o = ort.SessionOptions(); o.intra_op_num_threads = threads(); self.net = ort.InferenceSession(str(MODELS / self.FILE), o); self.quiet = np.array([float(v) for v in self.net.get_modelmeta().custom_metadata_map["learnable_sil_emb"].split(",")], np.float32)
    def __call__(self, x):
        F = log_mel(x, coarse=True); n = len(F); out = []; cache = fifo = np.zeros((0, 512), np.float32); known = None; whole = lambda v: np.array([v])
        for a in range(0, n, self.CHUNK * 8):
            lc = min(1, a // 8); f = F[a - lc * 8:min(a + (self.CHUNK + self.RIGHT) * 8, n)]; c, q = len(cache), len(fifo)
            P, H, E = (v[0] for v in self.net.run(["preds_diar", "preds_hires", "chunk_pre_encode_embs"], dict(chunk=np.pad(f, ((0, -len(f) % 8), (0, 0)))[None], chunk_lengths=whole(len(f)), spkcache=cache[None], spkcache_lengths=whole(c), fifo=fifo[None], fifo_lengths=whole(q))))
            k = min(self.CHUNK, math.ceil(len(f) / 8) - lc); s = c + q + lc; out.append(H[s * 8:(s + k) * 8]); fifo = np.concatenate([fifo, E[lc:lc + k]]); fp = np.concatenate([P[c:c + q], P[s:s + k]])
            if len(fifo) > self.FIFO:                   # the oldest part moves into the memory of who sounds how
                m = min(max(self.MOVE, k + q - self.FIFO), len(fifo)); cache = np.concatenate([cache, fifo[:m]]); known = None if known is None else np.concatenate([known, fp[:m]]); moved = fp[:m]; fifo, fp = fifo[m:], fp[m:]
                if len(cache) > self.CACHE: cache, known = self.compress(cache, np.concatenate([P[:c], moved]) if known is None else known)
        return np.concatenate(out)[:n]
    def compress(self, E, P):
        """Keep the most telling moments of every speaker (the published arrival-order speaker cache)."""
        n, per = len(E), self.CACHE // self.N - 1; lp, lq = np.log(np.maximum(P, .25)), np.log(np.maximum(1 - P, .25)); S = lp - lq + lq.sum(1, keepdims=True) - math.log(.5)
        S[(P <= .5) | ((S <= 0) & ((S > 0).sum(0) >= int(per * .5)))] = -np.inf; S[min(self.CACHE, n):] += .05
        for share, up in ((.75, 2), (1.5, 1)):
            top = np.argsort(-S, axis=0, kind="stable")[:int(per * share)]
            for k in range(self.N): S[top[:, k], k] -= up * math.log(.5)
        flat = np.concatenate([S, np.full((1, self.N), np.inf)]).T.ravel(); top = np.argsort(-flat, kind="stable")[:self.CACHE]; top = np.sort(np.where(np.isneginf(flat[top]), 10 ** 6, top)); t = top % (n + 1); off = (top == 10 ** 6) | (t >= n); t[off] = 0
        E, P = E[t].copy(), P[t].copy(); E[off] = self.quiet; P[off] = 0; return E, P

def muffled(x):
    """Telephone-like sound: next to nothing above 4 kHz while somebody speaks."""
    P = np.exp(log_mel(x)); loud = P.sum(1); P = P[loud > np.percentile(loud, 60)]; return bool(P[:, 103:].sum() < 1e-4 * P.sum()) if len(P) else False

def diarize(x):
    """Who speaks when: [(start, end, S1...)], numbered in order of appearance. Two people talking at once both appear."""
    old, *prints = by_voiceprint(x) or (None,)
    if not (MODELS / Voices.FILE).exists(): return old
    p = Voices()(x); n = len(p) + 200; T = []; solid = lambda L: sum(v >= 1.5 for v in {w: sum(q - p_ for p_, q, z in L if z == w) for *_, w in L}.values())
    for k in range(p.shape[1]):
        e = np.flatnonzero(np.diff(np.pad((p[:, k] > .5).astype(np.int8), 1))); L = []
        for a, b in zip(e[::2], e[1::2]):
            if L and a - L[-1][1] <= 30: L[-1][1] = b
            else: L.append([a, b])
        T += [[a, b, (k, 0)] for a, b in L if b - a > 5]
    # many people with a sentence each (street interviews, compilations): the model stops at eight and joins strangers; voiceprints do not
    if old and (not T or solid(old) >= 6 and solid(old) >= solid([(a / 100, b / 100, k) for a, b, k in T]) + 2): return old
    if old and muffled(x):                              # through a telephone it joins different voices, and misses speech that the voiceprints find
        T = unmix(T, n, *prints); K = sorted({k for *_, k in T}); names = sorted({w for *_, w in old}); A, B_ = np.zeros((len(K), n), bool), np.zeros((len(names), n), bool)
        for a, b, k in T: A[K.index(k), a:b] = True
        for a, b, w in old: B_[names.index(w), int(a * 100):int(b * 100)] = True
        O = A.astype(int) @ B_.T.astype(int); free = ~A.any(0)
        for y in np.argsort(-O.max(0)):
            k = int(O[:, y].argmax())
            if O[k, y] <= 50: continue
            O[k] = 0; e = np.flatnonzero(np.diff(np.pad((B_[y] & free).astype(np.int8), 1))); T += [[a, b, K[k]] for a, b in zip(e[::2], e[1::2]) if b - a > 10]
    order = {}; return [(round(a / 100, 3), round(min(b / 100, len(x) / SR), 3), order.setdefault(k, f"S{len(order) + 1}")) for a, b, k in sorted(T)]

def unmix(T, n, parts, cuts, P, alike=.5, least=250):
    """One "person" whose voiceprints fall into clearly different groups becomes several. T: [start, end, person] in 10 ms."""
    K = sorted({k for *_, k in T}); A, own, out = np.zeros((len(K), n), bool), {}, []
    for a, b, k in T: A[K.index(k), a:b] = True
    for part, c, v in zip(parts, cuts, P):
        if part[2] >= 1.0: t = np.unique(np.clip(c // 160, 0, n - 1)); share = A[:, t].mean(1); k = int(share.argmax()); share[k] > .6 and own.setdefault(K[k], []).append((v, t))
    for k in K:
        mine, L = [t for t in T if t[2] == k], own.get(k, []); G = groups(np.stack([v for v, _ in L]), alike) if len(L) > 1 else []; cover = []
        for g in G:
            c = np.zeros(n); [c.__setitem__(L[i][1], c[L[i][1]] + 1) for i in g]
            if (c > 0).sum() >= least: cover.append(c)
        if len(cover) < 2: out += mine; continue
        lab, known = np.argmax(cover, 0), np.max(cover, 0) > 0; usual = int(np.bincount(lab[known]).argmax())
        for a, b, _ in mine:                            # each stretch goes to the group its sound belongs to, changing over only where the voice does
            at = np.flatnonzero(known[a:b]) + a; seg = [[a, int(lab[at[0]]) if len(at) else usual]]
            for t in at:
                if lab[t] != seg[-1][1]: seg.append([int(t), int(lab[t])])
            out += [[s, e, (k[0], l)] for (s, l), e in zip(seg, [*[q[0] for q in seg[1:]], b]) if e - s > 5]
    return out

def groups(P, alike):
    """Join the two most alike groups of voiceprints until none are alike enough."""
    S, C = P @ P.T, [[i] for i in range(len(P))]
    while len(C) > 1:
        M = np.array([[S[np.ix_(a, b)].mean() if i < j else -9 for j, b in enumerate(C)] for i, a in enumerate(C)]); i, j = np.unravel_index(M.argmax(), M.shape)
        if M[i, j] < alike: break
        C[i] += C.pop(j)
    return C

def by_voiceprint(x, hop=2, near_=.33):
    """Overlapping ten-second windows are split into voices, each voice gets a voiceprint, and voiceprints that sound alike become one speaker.
    Used alone where the model above is missing, and to help it: (turns, voices, their samples, voiceprints)."""
    seg, emb = MODELS / "sherpa-onnx-pyannote-segmentation-3-0/model.onnx", MODELS / "wespeaker_en_voxceleb_resnet34_LM.onnx"
    if not (seg.exists() and emb.exists()): return None
    parts, cuts = voice_parts(x, seg, hop); P = voice_prints(x, cuts, emb); keep = [i for i, v in enumerate(P) if v is not None]; parts, cuts, P = ([L[i] for i in keep] for L in (parts, cuts, P))
    return (who_is_who(x, parts, np.stack(P), hop, near_) if keep else []), parts, cuts, P

def voice_parts(x, seg, hop):
    import onnxruntime as ort
    o = ort.SessionOptions(); o.intra_op_num_threads = threads(); net = ort.InferenceSession(str(seg), o); name = net.get_inputs()[0].name; W = 10 * SR; step = 270 / SR
    combos = [(), (0,), (1,), (2,), (0, 1), (0, 2), (1, 2)]; starts = list(np.arange(0, max(.01, len(x) / SR - 10 + hop), hop)); parts, cuts = [], []
    for s in starts:
        a = int(s * SR); w = np.pad(x[a:a + W], (0, max(0, W - len(x[a:a + W])))); best = net.run(None, {name: w[None, None].astype(np.float32)})[0][0].argmax(axis=1); on = np.zeros((len(best), 3), bool)
        for c, who in enumerate(combos):
            for k in who: on[best == c, k] = True
        for k in range(3):
            if on[:, k].sum() * step < .25: continue
            alone = on[:, k] & (on.sum(axis=1) == 1); use = alone if alone.sum() * step > .6 else on[:, k]; idx = np.flatnonzero(np.repeat(use, 270)[:W]) + 495; idx = idx[idx + a < len(x)][:5 * SR]
            if len(idx) < .25 * SR: continue
            parts.append((round(s / step), on[:, k], float(alone.sum() * step), s)); cuts.append(a + idx)
    return parts, cuts

def voice_prints(x, cuts, emb):
    import sherpa_onnx as so
    E = so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=str(emb), num_threads=threads())); out = []
    for c in cuts:
        st = E.create_stream(); st.accept_waveform(SR, x[c]); st.input_finished(); v = np.array(E.compute(st)) if E.is_ready(st) else None; out.append(None if v is None else v / (np.linalg.norm(v) + 1e-9))
    return out

def who_is_who(x, parts, P, hop, near_):
    F = 589; step = 270 / SR; first = 991 / 2 / SR; T = int(len(x) / SR / step) + 2; starts = list(np.arange(0, max(.01, len(x) / SR - 10 + hop), hop))
    N = len(P); D = 1 - P @ P.T; solid = [i for i in range(N) if parts[i][2] >= 1.0] or list(range(N)); C = [[i] for i in solid]
    if len(solid) > 5:                                  # through a telephone or a cheap microphone even different voices look alike: raise the bar by how alike the least alike pairs are
        low = float(np.percentile((1 - D[np.ix_(solid, solid)])[np.triu_indices(len(solid), 1)], 20))
        if low < .45: near_ = min(.55, near_ + max(0, 1.3 * (low - .05)))         # (above that it is simply one person)
    while len(C) > 1:                                   # join the two most alike groups until none are alike enough
        M = np.array([[D[np.ix_(a, b)].mean() if i < j else 9 for j, b in enumerate(C)] for i, a in enumerate(C)]); i, j = np.unravel_index(M.argmin(), M.shape)
        if M[i, j] > 1 - near_: break
        C[i] += C.pop(j)
    lab = {i: c for c, g in enumerate(C) for i in g}; mid = [P[g].mean(axis=0) for g in C]
    mid = [m / (np.linalg.norm(m) + 1e-9) for m in mid]; win_ = {}
    for i in range(N): win_.setdefault(parts[i][3], []).append(i)
    for g in win_.values():                             # voices told apart inside one window cannot be the same person
        best = max(permutations([*range(len(C)), *[-1] * max(0, len(g) - len(C))], len(g)), key=lambda q: sum(float(P[i] @ mid[c]) if c >= 0 else 0 for i, c in zip(g, q))) if len(C) ** len(g) < 5000 else [lab.get(i, int(np.argmax([P[i] @ m for m in mid]))) for i in g]
        for i, c in zip(g, best): lab[i] = c if c >= 0 else int(np.argmax([P[i] @ m for m in mid]))
    act, seen, num = np.zeros((T + F, len(C))), np.zeros(T + F), np.zeros(T + F)
    for s in starts: a = round(s / step); seen[a:a + F] += 1
    by = {}
    for i, (a, on, _, s) in enumerate(parts): by.setdefault((s, lab[i]), []).append((a, on)); num[a:a + F] += on
    for (s, c), L in by.items(): act[L[0][0]:L[0][0] + F, c] += np.any([on for _, on in L], axis=0)
    act /= np.maximum(seen, 1)[:, None]; num = np.round(num / np.maximum(seen, 1)).astype(int); out, order = [], {}
    pick = np.zeros_like(act, bool)
    for t in np.flatnonzero(num): 
        for c in np.argsort(-act[t])[:num[t]]: pick[t, c] = act[t, c] > .2
    for c in range(len(C)):
        run_ = []
        for t in np.flatnonzero(pick[:, c]):
            if run_ and (t - run_[-1][1]) * step <= .5: run_[-1][1] = t
            else: run_.append([t, t])
        out += [(a * step + first, b * step + first + step, c) for a, b in run_ if (b - a) * step > .2]
    return [(round(s, 3), round(min(e, len(x) / SR), 3), order.setdefault(c, f"S{len(order) + 1}")) for s, e, c in sorted(out)]

def speech_regions(x, G):
    """Where to listen for words: the voice detector, again with quiet parts lifted, and wherever the sound tagger hears a voice."""
    dur = len(x) / SR; seg = vad_segments(x); free = lambda s, e: sum(max(0, min(e, q) - max(s, p)) for p, q in seg) < .2 * (e - s)
    seg += [(s, e) for s, e in vad_segments(level(x)) if free(s, e)]; more = [(s, e) for s, e, L in (G or {}).get("events", []) if voice_p(L) >= .4]
    t = np.zeros(int(dur * 10) + 2, bool)
    for s, e in more: t[int(s * 10):int(e * 10) + 1] = True
    for s, e in seg: t[max(0, int(s * 10) - 2):int(e * 10) + 3] = False
    run_ = []
    for i in np.flatnonzero(t):
        if run_ and i - run_[-1][1] <= 3 and i - run_[-1][0] < 150: run_[-1][1] = i
        else: run_.append([i, i])
    return sorted(seg + [(a / 10, min(dur, (b + 1) / 10)) for a, b in run_ if b - a >= 4])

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
        G = tag_sounds(x, dur); rows = G and [(k, z) for k, _, z in G["rows"]]
        if G is None: T["problems"].append("sound tagging model missing")
        else:
            T["sounds"] = [dict(start=round(s, 2), end=round(min(e, dur), 2), label=n, peak=p, group=i) for i, (s, e, L) in enumerate(G["events"]) for n, p in L[:4]]
            T["level_curve_db"] = [round(r[1] - 20 * math.log10(gain), 1) for r in G["rows"]]; T["unnamed_sounds"] = [[round(s, 2), round(min(e, dur), 2), G["guess"].get(s, [])] for s, e, L in G["events"] if not L]
        if rec is None and all((MODELS / m).exists() for m in ("silero_vad.onnx", *(f"sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/{n}" for n in ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")))): rec = Listener()
        if rec is None: T["problems"].append("speech model missing: speech was NOT transcribed")
        else:
            voices = [(s, e) for s, e, L in (G or {}).get("events", []) if voice_p(L) >= .5]; seg = speech_regions(x, G)
            t1 = time.time(); who = diarize(x); t2 = time.time()
            if who is None: T["problems"].append("speaker model missing")
            elif not (MODELS / Voices.FILE).exists(): T["problems"].append("newer speaker model missing: voices are told apart less reliably")
            if not rec.reader: T["problems"].append("second speech model missing: the words come from one engine only")
            W, both = transcribe(rec, x, seg, who); T["overlaps"] = [[round(s, 2), round(e, 2)] for s, e in both]; T["timing"] = dict(sounds_and_voice=round(t1 - t0, 1), speakers=round(t2 - t1, 1), words=round(time.time() - t2, 1), heard_seconds=round(rec.seconds, 1))
            for L in to_lines(W):
                s_, e_ = L[0][1], L[-1][2]; heard = max([voice_p(z.items()) for k, z in rows or [] if k < e_ and k + 1 > s_] or [0 if rows else 1]); text = " ".join(w[0] for w in L); u = text.lower().split(); loop = len(u) > 12 and len(set(u)) / len(u) < .3
                T["speech"].append(dict(start=round(s_, 3), end=round(e_, 3), text=text, speaker=L[0][5], doubtful=[w[0] for w in L if w[4]], uncertain=bool(loop or sum(w[4] for w in L) > len(L) / 2), unlikely=heard < .1, background=L[0][6],
                                        words=[[w[0], round(w[1], 2), round(w[2], 2), round(w[3], 2)] for w in L], other=[[w[0], w[7]] for w in L if len(w) > 7 and w[7] and w[3] < -.35]))
            T["wordless"] = [[round(s, 2), round(e, 2)] for s, e in voices if not any(L["start"] < e and L["end"] > s for L in T["speech"])]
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
    global _ocr, _any_text
    cpu = Path("/proc/cpuinfo").read_text() if Path("/proc/cpuinfo").exists() else ""
    import logging; logging.disable(logging.CRITICAL)
    from rapidocr import EngineType, RapidOCR
    try: import openvino; kind = EngineType.OPENVINO      # about 2.6x faster per core than onnxruntime on x86
    except ImportError: kind = EngineType.ONNXRUNTIME
    eng = RapidOCR(params={"Global.max_side_len": 4000, "Det.limit_type": "max", "Det.limit_side_len": size, "Global.text_score": 0.35, "Global.log_level": "critical", "Det.engine_type": kind, "Rec.engine_type": kind,
                           "EngineConfig.onnxruntime.intra_op_num_threads": 1, "EngineConfig.openvino.inference_num_threads": 1,
                           "EngineConfig.openvino.enable_cpu_pinning": False,       # otherwise every reader process sits on the same core
                           "EngineConfig.openvino.inference_precision_hint": "bf16" if "amx_bf16" in cpu else "f32"})
    eng._load_rec_model() if hasattr(eng, "_load_rec_model") else None; rec = getattr(eng, "text_rec", None)
    if hasattr(rec, "resize_norm_img") and hasattr(rec, "rec_batch_num"):       # a few fixed line widths: every new size makes the engine prepare itself again, at five times the cost of reading
        rec.rec_batch_num, fit = 1, rec.resize_norm_img; rec.resize_norm_img = lambda im, r: fit(im, next((w / 48 for w in (320, 400, 480, 640, 800, 960, 1280, 1600, 2240, 3200) if w / 48 >= r), r))
    _ocr = lambda im: eng(im, use_det=True, use_cls=False, use_rec=True, box_thresh=.5)
    _any_text = lambda im: getattr(eng(im, use_det=True, use_cls=False, use_rec=False, box_thresh=.45), "boxes", None) is not None

def _ocr_one(task):
    """Read one frame, or a rectangle of it. Boxes come back as fractions of the whole frame."""
    key, path, rect = task
    im = cv2.imread(path); H, W = im.shape[:2]; x0, y0, x1, y1 = rect or (0, 0, 1, 1)
    X0, Y0, X1, Y1 = int(x0 * W), int(y0 * H), max(int(x1 * W), int(x0 * W) + 8), max(int(y1 * H), int(y0 * H) + 8); im = im[Y0:Y1, X0:X1]
    h, w = im.shape[:2]; k = 2 if max(h, w) < 700 else 1
    try:
        if rect:                                        # most close-ups hold no text; a quick look at reduced size settles that
            q = max(.35 * k, .5)
            if not _any_text(cv2.resize(im, None, fx=q, fy=q, interpolation=cv2.INTER_AREA)): return key, [], None
        if k > 1: im = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        r = _ocr(im)
    except Exception as e: return key, None, str(e)[:200]
    out = []
    for t, sc, b in zip(r.txts or [], r.scores or [], np.asarray(r.boxes) if r.txts else []):
        a, c, e, f = float(b[:, 0].min()) / (w * k), float(b[:, 1].min()) / (h * k), float(b[:, 0].max()) / (w * k), float(b[:, 1].max()) / (h * k)
        # words sliced by the edge of a crop are fragments; the full line is read elsewhere
        if rect and ((a < .012 and x0 > .002) or (e > .988 and x1 < .998) or (c < .01 and y0 > .002) or (f > .99 and y1 < .998)): continue
        if t.strip(): out.append(dict(text=t.strip(), score=round(float(sc), 3), box=[round(x0 + a * (x1 - x0), 4), round(y0 + c * (y1 - y0), 4), round(x0 + e * (x1 - x0), 4), round(y0 + f * (y1 - y0), 4)]))
    return key, out, None

def flat(t): return re.sub(r"[\W_]", "", t.lower())

def same_text(a, b):
    if re.findall(r"\d+", a) != re.findall(r"\d+", b): return False      # a changed number is new information
    a, b = flat(a), flat(b)
    return a == b or (len(a) > 5 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.87)

def near(a, b): return abs(a[0] + a[2] - b[0] - b[2]) < .16 and abs(a[1] + a[3] - b[1] - b[3]) < .12

def covers(m, box):
    i = max(0, min(m[2], box[2]) - max(m[0], box[0])) * max(0, min(m[3], box[3]) - max(m[1], box[1]))
    return i / max(1e-9, (box[2] - box[0]) * (box[3] - box[1]))

def moving(job):
    with open(job.p("frames.csv")) as f: return np.array([abs(float(r["camera_x"])) + abs(float(r["camera_y"])) for r in csv.DictReader(f)])

def fold(lines, mv, fps):
    """While the camera moves, one sign is read again and again, often cut off or blurred. Those partial readings are marked as part
    of the best reading. Captions and other fixed overlays are left alone, and so is anything with a number of its own."""
    span = lambda t: (t["last"] - t["first"] + 1) / fps; good = lambda t: t["score"] ** 3 * min(24, len(flat(t["text"]))) * (1 + min(2, span(t)))
    fixed = lambda t: "box0" in t and t["score"] > .9 and span(t) >= .5 and sum(abs(p - q) for p, q in zip(t["box0"], t["box"])) < .012; keep = []
    for t in sorted(lines, key=good, reverse=True):
        a = flat(t["text"]); best = None
        if not fixed(t) and float(np.median(mv[max(0, t["first"] - 2):max(t["first"], t["last"]) + 3])) > .4 and a:
            for u in keep:
                b = flat(u["text"]); same = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
                if max(t["first"] - u["last"], u["first"] - t["last"]) > 1.5 * fps or fixed(u) or not set(re.findall(r"\d", a)) <= set(re.findall(r"\d", b)): continue
                if a in b or len(a) > 3 and same >= .7 * len(a) or len(a) == 3 and same == 3: best = u; break
        if best:
            t["part_of"] = best["text"]
            if len(a) >= max(4, .5 * len(flat(best["text"]))): best["first"], best["last"] = min(best["first"], t["first"]), max(best["last"], t["last"])        # a stray letter says nothing about when the sign was visible
        else: keep.append(t)

def bands(a, b):
    """Full-width strips where two frames differ, as (top, bottom) fractions; None means re-read everything."""
    d = cv2.resize(cv2.absdiff(a, b), (a.shape[1] // 5, a.shape[0] // 5), interpolation=cv2.INTER_AREA).max(axis=2).astype(np.float32)
    rows = np.flatnonzero((d > 10 + 2 * float(np.median(d))).any(axis=1)); n = d.shape[0]; out = []
    for r in rows:
        if out and r - out[-1][1] <= 6: out[-1][1] = r
        else: out.append([r, r])
    out = [(max(0, (p - 6) / n), min(1, (q + 7) / n)) for p, q in out]
    return None if sum(q - p for p, q in out) > .6 else out

TEXT_LOOKS = .5                           # close-ups checked for text, as a multiple of the whole frames shown; things too brief for the whole frames are always checked

def stage_text(job, a):
    if not job.video: return
    fr, fi, M = job.frames(), jload(job.p("frames.json")), jload(job.p("moments.json")); times = [f["t"] for f in fr]; end = fi["end"]; asp = job.video["width"] / job.video["height"]
    path = lambda n: str(job.p("keep", f"f{n:07d}.jpg")); T = len(times); t0 = time.time()
    small = {n: cv2.resize(cv2.imread(path(n)), (max(20, round(640 * min(1, asp) / 5) * 5), max(20, round(640 * min(1, 1 / asp) / 5) * 5)), interpolation=cv2.INTER_AREA) for n in fi["read"]}
    W, plan, tasks = [], [], []
    for n in fi["read"]:
        if W and same_look(small[n], small[W[-1]]): continue
        cutn = W and any(fr[k]["cut"] for k in range(W[-1] + 1, n + 1))
        B = None if not W or cutn else bands(small[W[-1]], small[n])
        plan.append(B); W.append(n); tasks += [((n, None), path(n), None)] if B is None else [((n, k), path(n), (0, p, 1, q)) for k, (p, q) in enumerate(B)]
    got, fails = {}, []
    size = max(1280, int(.6 * max(job.video["width"], job.video["height"])))
    with get_context("spawn").Pool(min(threads(), max(1, len(tasks))), _ocr_init, (size,)) as pool:
        def read(tasks):
            for key, r, err in pool.imap_unordered(_ocr_one, tasks, chunksize=1):
                if err: fails.append(dict(frame=key[0], error=err))
                got[key] = r or []
        read(tasks); t1 = time.time(); more = []; brief = set()
        for m in M:                                     # what a whole-frame reading cannot have caught: gone, changed again, or come and gone within one change before the next reading
            if not m["kept"]: continue
            gone = min([m["gone_frame"] or T] + [q["first"] for q in M if m["last"] < q["first"] < (m["gone_frame"] or T) and covers(q["box"], m["box"]) > .5])
            if not any(m["last"] <= w < gone for w in W) or m["first"] < m["last"] and not any(m["first"] <= w < m["last"] for w in W): brief.add(m["id"])
            if gone - m["first"] <= 3: m["show"] = sorted({m["first"], *m["show"]})                       # so short that the settled picture may already be the next thing
        strong = {m["id"] for m in sorted((m for m in M if m["kept"] and m["id"] not in brief), key=lambda m: -m["strength"])[:round(TEXT_LOOKS * len(fi["whole"]))]}
        for m in M:
            if m["id"] not in brief and m["id"] not in strong: continue
            b = m["box"]; lit = [n for n in W if m["last"] <= n < (m["gone_frame"] or T)][:2]
            if m["id"] not in brief and any(L["score"] > .93 and covers(m["box"], L["box"]) > .5 for n in lit for k, v in got.items() if k[0] == n for L in v): continue
            px, py = max(.06, (b[2] - b[0]) * .25), max(.03, (b[3] - b[1]) * .3); r = (max(0, b[0] - px), max(0, b[1] - py), min(1, b[2] + px), min(1, b[3] + py))
            more += [((n, f"m{m['id']}"), path(n), r) for n in m["show"] if n >= m["first"]]
        read(more); t2 = time.time()
        # what is on screen at each whole frame, carrying over bands that did not change
        state, prev = [], []
        for n, B in zip(W, plan):
            if B is None: cur = got[(n, None)]
            else:
                new = [L for k in range(len(B)) for L in got[(n, k)]]; cur = []
                for L in prev:
                    y0, y1 = L["box"][1], L["box"][3]; hit = [(p, q) for p, q in B if p < y1 and q > y0]
                    if not hit: cur.append(L)
                    elif not all(p <= y0 - .004 or p == 0 for p, q in hit) or not all(q >= y1 + .004 or q == 1 for p, q in hit):        # the band's edge runs through this line: read it whole
                        if any(covers(o["box"], L["box"]) > .5 for o in new): continue
                        r = (0, max(0, min(y0 - .03, *[p for p, _ in hit])), 1, min(1, max(y1 + .03, *[q for _, q in hit]))); key, R, err = pool.apply(_ocr_one, (((n, f"line{len(got)}"), path(n), r),)); got[key] = R or []
                        new += [o for o in R or [] if not any(covers(v["box"], o["box"]) > .5 for v in new + cur)]
                cur += new
            state.append(cur); prev = cur
    log(f"  whole frames read: {len(tasks)} in {t1 - t0:.1f}s, close-ups: {len(more)} in {t2 - t1:.1f}s"); tasks += more
    inside = lambda lo, hi, box: [m for m in M if lo < m["first"] <= hi and covers(m["box"], box) > .4]
    tracks, live = [], []
    for i, (n, cur) in enumerate(zip(W, state)):
        nxt = []
        for L in cur:
            t = next((t for t in live if t not in nxt and same_text(t["text"], L["text"]) and near(t["box"], L["box"])), None)
            if not t:
                t = dict(text=L["text"], score=L["score"], box=L["box"], box0=L["box"], first=n, last=n, at=i)
                if i and not fr[n]["cut"]:                           # find the exact frame it appeared on
                    ms = inside(W[i - 1], n, L["box"]); hit = [m for m in ms if any(same_text(o["text"], L["text"]) for f in m["show"] if f >= m["first"] for o in got.get((f, f"m{m['id']}"), []))]
                    if hit or ms: t["first"] = (hit[0] if hit else ms[-1])["first"]
                tracks.append(t)
            t["last"] = W[i + 1] - 1 if i + 1 < len(W) else T - 1; t["at"] = i; t["box"] = L["box"]
            if L["score"] > t["score"]: t.update(text=L["text"], score=L["score"])
            nxt.append(t)
        for t in live:
            if t in nxt: continue
            if i - t["at"] == 1:                                     # just disappeared: exact frame, or bridge one missed reading
                ms = inside(W[t["at"]], n, t["box"])
                if ms: t["last"] = ms[0]["first"] - 1
                elif not fr[n]["cut"]: nxt.append(t)
            elif i - t["at"] == 2:                                   # gone for good, with no clear moment: the strongest change that touches it, or else half way
                lo, hi = W[t["at"]], W[t["at"] + 1]; ms = [m for m in M if lo < m["first"] <= hi and covers(m["box"], t["box"]) > .1]
                t["last"] = max(ms, key=lambda m: m["strength"])["first"] - 1 if ms else (lo + hi) // 2
        live = nxt
    looks = sorted([(n, (0, 0, 1, 1), cur) for n, cur in zip(W, state)] + [(k[0], r, got.get(k, [])) for k, _, r in more], key=lambda v: v[0])
    for m in M:                                                      # text caught only by the close look at a sudden change
        for f in m["show"]:
            for o in got.get((f, f"m{m['id']}"), []) if f >= m["first"] else []:
                if covers(m["box"], o["box"]) < .3: continue
                stop = (m["gone_frame"] or 10 ** 9) - 1; stop = min(stop, next((w - 1 for w in W if w > f), T - 1) if stop > T else stop)
                if f < m["last"] and any(g >= m["last"] and (g, f"m{m['id']}") in got and not any(same_text(v["text"], o["text"]) for v in got[(g, f"m{m['id']}")]) for g in m["show"]): stop = min(stop, m["last"] - 1)        # it came and went within this change
                stop = next((g - 1 for g, r, seen in looks if f < g <= stop and r[0] <= o["box"][0] and r[1] <= o["box"][1] and r[2] >= o["box"][2] and r[3] >= o["box"][3] and not any(same_text(v["text"], o["text"]) for v in seen)), stop)        # a later look at the same place no longer shows it
                t = next((t for t in tracks if same_text(t["text"], o["text"]) and near(t["box"], o["box"]) and t["first"] <= stop + 12 and f <= t["last"] + 12), None)
                if t:
                    t["first"], t["last"] = min(t["first"], m["first"] if m["last"] - m["first"] < 3 else f), max(t["last"], f if t["last"] >= f else stop)
                    if o["score"] > t["score"]: t.update(text=o["text"], score=o["score"])
                else: tracks.append(dict(text=o["text"], score=o["score"], box=o["box"], first=m["first"] if m["last"] - m["first"] < 3 else f, last=stop))
    for t in tracks: t["last"] = max(t["last"], t["first"])
    tracks.sort(key=lambda t: (t["first"], t["box"][1], t["box"][0])); lines = []
    for t in tracks:                                                 # typing: keep the finished line, from its first letters
        done = next((u for u in tracks if u is not t and len(flat(u["text"])) > len(flat(t["text"])) >= 1 and flat(u["text"]).startswith(flat(t["text"])[:-1] or "?") and abs(u["box"][0] - t["box"][0]) < .02 and abs(u["box"][1] - t["box"][1]) < .02
                     and u["first"] >= t["first"] and u["first"] - t["last"] <= fi["fps"] * .7), None)
        if done: done["typed_from"] = min(done.get("typed_from", t["first"]), t.get("typed_from", t["first"])); continue
        lines.append(t)
    fold(lines, moving(job), fi["fps"])
    out = [dict(start=round(times[t["first"]], 4), end=round(times[min(t["last"] + 1, T - 1)] if t["last"] + 1 < T else end, 4), text=t["text"], score=t["score"], box=t["box"], frames=[t["first"], min(t["last"], T - 1)],
                **({"part_of": t["part_of"]} if "part_of" in t else {}), **({"typed_from": round(times[t["typed_from"]], 3)} if "typed_from" in t else {})) for t in lines]
    jsave(job.p("text.json"), dict(readings=len(tasks), failures=fails, lines=out))
    log(f"  {len(out)} on-screen text line(s) from {len(tasks)} readings in {time.time() - t0:.0f}s")


# ---------- outputs ----------
def junk(L): return L["score"] < .6 or (L["score"] < .9 and len(re.sub(r"\W", "", L["text"])) < 2)

def unsure(S):
    """Words that may be wrong, with what the other engine heard: 'hull (or: hole)'."""
    alt = dict(S.get("other", [])); return [f"{w} (or: {alt.pop(w)})" if w in alt else w for w in S["doubtful"]] + [f"{w} (or: {a})" for w, a in alt.items() if w not in S["doubtful"]]

def events(job):
    ev = []
    for c in job.info["chapters"]: ev.append((float(c["start_time"]), float(c["end_time"]), "CHAPTER", c.get("tags", {}).get("title", "")))
    for s in (jload(job.p("embedded.json")) or {}).get("subs", []):
        if s["file"]: ev += [(p, q, f"SUBTITLE[{s['language'] or s['stream']}]", t.replace("\n", " / ")) for p, q, t in read_srt(job.p("embedded", s["file"]))]
    for f in sorted([*job.dir.glob("download_*.vtt"), *job.dir.glob("download_*.srt")]): ev += [(p, q, f"SUBTITLE[{f.stem.split('.')[-1]}]", t.replace("\n", " / ")) for p, q, t in read_srt(f)]
    tr = jload(job.p("audio.json")) or []
    for T in tr:
        k = f"[track {T['track']}]" if len(tr) > 1 else ""
        ev += [(s["start"], s["end"], "SPEECH" + k, (f"{s['speaker']}: " if s["speaker"] else "") + s["text"] + (" [faint background voice, unsure]" if s.get("background") else " [unverified]" if s["unlikely"] else " [uncertain]" if s["uncertain"] else f" [unsure: {', '.join(unsure(s))}]" if unsure(s) else "") + "".join(f' [caption; heard unclearly as "{p}"]' if len(s["from_captions"]) == 1 else f' ["{q}" from caption, heard unclearly as "{p}"]' for p, q in s.get("from_captions", []))) for s in T["speech"]]
        ev += [(p, q, "SPEECH" + k, "[voice heard, no words recognised]") for p, q in T.get("wordless", [])]
        by = {}
        for q in T["sounds"]: by.setdefault(q["group"], []).append(q)
        for g in by.values():
            a, b = g[0]["start"], g[0]["end"]; talk = any(q["start"] < b and q["end"] > a for q in T["speech"]); L = [q for q in g if not (talk and q["label"] in VOICE)]
            if L: ev.append((a, b, "SOUND" + k, ", ".join(f"{q['label']} ({q['peak']:.2f})" for q in L)))
        ev += [(a, b, "SOUND" + k, "[a sound, not recognised" + (f"; perhaps {' or '.join(g)}" if g else "") + "]") for a, b, g in T.get("unnamed_sounds", []) if not any(q["start"] < b and q["end"] > a for q in T["speech"])]
    for L in (jload(job.p("text.json")) or {}).get("lines", []):
        if junk(L) or "part_of" in L or L["score"] < .8 and L["end"] - L["start"] < .15: continue
        ev.append((L["start"], L["end"], "TEXT", L["text"] + (" [uncertain]" if L["score"] < .7 else "") + (f" (typed from {ts(L['typed_from'])})" if "typed_from" in L else "")))
    if job.p("frames.csv").exists():
        shot = 1
        for f in job.frames():
            if f["cut"]: shot += 1; ev.append((f["t"], f["t"], "CUT", f"shot {shot} starts"))
    ev += [(p, q, "CAMERA", w) for p, q, w in (jload(job.p("frames.json")) or {}).get("camera", [])]
    rv = jload(job.p("review.json")) or {}
    by = {}
    for s in jload(job.p("sheets.json")) or []:
        if s["sheet"] in rv: by.setdefault(rv[s["sheet"]], []).append(s)
    for n, S in by.items():
        L = timed(n); ev += [(t, u, "SEEN", x) for (t, x), u in zip(L, [max(q, p) for (p, _), (q, _) in zip(L, L[1:])] + [max(L[-1][0], max(s["end"] for s in S))])]
    rank = dict(CHAPTER=0, CUT=1, SEEN=2)
    return sorted(ev, key=lambda e: (round(e[0], 3), rank.get(e[2], 3)))

def captions(T, lines):
    """The on-screen lines that are captions of the speech: those that repeat what is being said, and others at the same place and size.
    Each gets the number of the spoken line it repeats."""
    mid = lambda L: ((L["box"][1] + L["box"][3]) / 2, L["box"][3] - L["box"][1], (L["box"][0] + L["box"][2]) / 2); sure = []
    for L in T:
        w = [bare(k) for k in L["text"].split() if bare(k)]; best = (0, None)
        for k, S in enumerate(lines):
            if L["start"] > S["end"] + .6 or L["end"] < S["start"] - .6: continue
            best = max(best, (sum(m.size for m in difflib.SequenceMatcher(None, w, [bare(q[0]) for q in S["words"]], autojunk=False).get_matching_blocks()), -k), key=lambda v: v[0])
        if w and best[0] >= .6 * len(w):
            L["of"] = -best[1]
            if best[0] >= 2: sure.append((*mid(L), best[0]))
    if len(sure) < 2 and sum(n for *_, n in sure) < 4: return []
    x = sorted(q[2] for q in sure); x = x[len(x) // 2] if x[-1] - x[0] < .05 and len(x) > 2 else None               # all centred on the same spot
    like = [L for L in T if any(abs(mid(L)[0] - y) < .02 and .7 < mid(L)[1] / h < 1.4 for y, h, *_ in sure) and (x is None or abs(mid(L)[2] - x) < .05)]
    return [L for L in like if sum(abs(Q["start"] - L["start"]) < .05 and Q not in like for Q in T) < 2]       # not one row of a sign or a title page

def cross_check(job):
    """Compare what was said with its captions. Words heard unclearly take the caption's wording, and the line says so; other
    differences are returned for a look, as (time, heard, on screen)."""
    X, A, out = jload(job.p("text.json")), jload(job.p("audio.json")), []
    if not X or not A: return out
    T = sorted((L for L in X["lines"] if L["score"] > .8 and len(L["text"]) > 2 and "part_of" not in L), key=lambda L: (L["start"], L["box"][1], L["box"][0]))
    lines = [s for t in A for s in t["speech"]]; T = captions(T, lines)
    for k, S in enumerate(lines if T else []):
        W = S["words"]; C = [(w, L["start"], L["end"]) for L in T if L.get("of", k) == k and L["start"] < S["end"] + .6 and L["end"] > S["start"] - .6 for w in L["text"].split() if bare(w)]
        if not C or not W: continue
        ops = difflib.SequenceMatcher(None, [bare(w[0]) for w in W], [bare(c[0]) for c in C], autojunk=False).get_opcodes(); same = sum(b - a for op, a, b, _, _ in ops if op == "equal"); put = []
        if same < .3 * len(W):
            K = [c for c in C if min(c[2], S["end"]) - max(c[1], S["start"]) > .4]; all_ = "".join(bare(w) for L in T if L["start"] < S["end"] + 2 and L["end"] > S["start"] - 2 for w in L["text"].split())
            m = sum(q.size for q in difflib.SequenceMatcher(None, "".join(bare(w[0]) for w in W), all_, autojunk=False).get_matching_blocks() if q.size > 3)
            if len(K) > 1 and not S.get("background") and m < .5 * sum(len(bare(w[0])) for w in W): out.append((S["start"], S["text"], " ".join(c[0] for c in K)))
            continue
        for op, a, b, c, d in ops:
            if op == "equal": S["doubtful"] = [q for q in S["doubtful"] if q not in [w[0] for w in W[a:b]]]; continue
            t0, t1 = (W[a][1], W[b - 1][2]) if b > a else (0, 0); low = [w[3] for w in W[a:b]]; K = [w for w, p, q in C[c:d] if p < t1 + .35 and q > t0 - .1]
            if not low: continue
            if op == "delete" or not K:
                if b - a == 1 and low[0] < -.3 and W[a][0] not in S["doubtful"]: S["doubtful"].append(W[a][0])       # heard faintly, and the caption does not have it
                continue
            heard, seen = " ".join(w[0] for w in W[a:b]), " ".join(K)
            if bare(heard) in bare(seen): continue                                        # only the spacing differs, or the next caption is already up
            alike = difflib.SequenceMatcher(None, bare(heard), bare(seen)).ratio()
            if not re.search(r"\d", heard + seen) and len(K) <= b - a + 3 and (min(low) < -.5 and sum(low) / len(low) < -.15 or min(low) < -.2 and alike >= .45): put.append((a, b, K))
            elif alike < .9 and (b - a == d - c or min(low) < -.1): out.append((W[a][1], heard, seen))
        for a, b, K in reversed(put):
            old = W[a:b]; s, e = old[0][1], old[-1][2]; tail = re.search(r"[.,!?;:]*$", old[-1][0]).group(); caps = all(k.isupper() for k in K); K = [k.lower() for k in K] if caps else K
            if caps and old[0][0][:1].isupper(): K[0] = K[0][:1].upper() + K[0][1:]
            K[-1] = re.sub(r"[.,!?;:]+$", "", K[-1]) + tail; W[a:b] = [[k, round(s + i * (e - s) / len(K), 3), round(s + (i + 1) * (e - s) / len(K), 3), -.2, *old[0][4:]] for i, k in enumerate(K)]
            S["doubtful"] = [q for q in S["doubtful"] if q not in [w[0] for w in old]]
            S.setdefault("from_captions", []).insert(0, [" ".join(w[0] for w in old), " ".join(K)])
        S["text"] = " ".join(w[0] for w in W)
    jsave(job.p("audio.json"), A); return out

def look_closer(job):
    """Moments worth a second look, each with the command that settles it."""
    L, d = [], "<dir>"; fi = jload(job.p("frames.json"))
    if job.video and fi:
        fr = job.frames(); sh = sorted({n for s in jload(job.p("sheets.json")) or [] if s["sheet"].startswith("frames") for n in s["frames"]}); G = []
        for a, b in zip(sh, sh[1:] + [len(fr) - 1]):
            hid = [f["motion"] for f in fr[a + 1:b] if not f["cut"]]
            if len(hid) >= 3 and sum(hid) / len(hid) > 5: G.append([sum(hid), a, b])
        G = sorted(sorted(G, reverse=True)[:6], key=lambda g: g[1]); M = []
        for w, a, b in G:
            if M and a <= M[-1][1] + 2: M[-1][1] = b
            else: M.append([a, b])
        for a, b in M: L.append(f"{ts(fr[a]['t'])}-{ts(fr[b]['t'])} fast action between the frames shown: `vx strip {d} {ts(fr[a]['t'])} {ts(fr[b]['t'])}`")
        if fi.get("moments_not_pictured"): L.append(f"{fi['moments_not_pictured']} weaker sudden changes have no close-up (moments.json)")
    for T in jload(job.p("audio.json")) or []:
        for S in T["speech"]:
            if S["doubtful"] and not S.get("background") and not S["unlikely"]: L.append(f"{ts(S['start'])} unsure of the word(s) {', '.join(S['doubtful'][:8])}: check captions and context")
        for s, e in T.get("wordless", []): L.append(f"{ts(s)}-{ts(e)} a voice without recognisable words: `vx listen {d} {ts(s)} {ts(e)}`")
    L += [f"{ts(t)} heard \"{a}\", but the screen says \"{b}\"" for t, a, b in jload(job.p("conflicts.json")) or []]
    return L

def coverage(job):
    ok, gap, note, todo = [], [], [], []
    V, E = job.video, jload(job.p("embedded.json")) or {}
    if V:
        F = jload(job.p("frames.json"))
        if not F: gap.append("Frames were not scanned.")
        else:
            ok.append(f"All {F['decoded']} frames decoded and compared region by region ({F['unique']} are unique).")
            if F["packets"] and F["decoded"] < F["packets"]:
                (gap if F["decode_errors"] else note).append(f"The file holds {F['packets']} video packets and {F['decoded']} frames came out" + ("." if F["decode_errors"] else ", with no decoding errors: the rest are hidden by the file itself (for example, a trimmed start)."))
            if F["decode_errors"]: gap.append(f"{F['decode_errors']} decoder error line(s); see decode_errors.log.")
            if job.duration - F["end"] > 1.0: note.append(f"The picture ends at {ts(F['end'])}, {job.duration - F['end']:.1f}s before the file does.")
            if "whole_shown" in F: ok.append(f"{F['whole_shown']} whole frames and {F['closeups']} close-ups laid out for viewing; {F['moments']} sudden changes found.")
            if F.get("moments_not_pictured"): note.append(f"{F['moments_not_pictured']} weaker sudden changes have no close-up; they are listed in moments.json.")
            if F["moments"] > F["moments_kept"]: note.append(f"Very busy picture: the {F['moments'] - F['moments_kept']} weakest of {F['moments']} sudden changes were not examined closely.")
            sh, rv = jload(job.p("sheets.json")) or [], jload(job.p("review.json")) or {}
            miss = [s["sheet"] for s in sh if s["sheet"] not in rv]
            (todo if miss else ok).append(f"Sheets looked at by Claude: {len(sh) - len(miss)} of {len(sh)}." + (f" Still to view: {', '.join(miss)}" if miss else ""))
            X = jload(job.p("text.json"))
            if not X: gap.append("On-screen text was not read.")
            else:
                if X["failures"]: gap.append(f"{len(X['failures'])} text reading(s) failed.")
                low, bad = sum(L["score"] < .7 and not junk(L) for L in X["lines"]), sum(map(junk, X["lines"]))
                frag = sum("part_of" in L for L in X["lines"])
                if frag: note.append(f"{frag} partial readings of moving signs were folded into the full reading (all are in text.json).")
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
        un = [s for s in T["speech"] if s["uncertain"] and not s["unlikely"] and not s.get("background")]; no = sum(s["unlikely"] for s in T["speech"])
        if no: note.append(f"{k}: {no} line(s) are unverified: words were recognised but no clear voice was detected, so they may be sung lyrics or misheard music.")
        if un: note.append(f"{k}: {len(un)} speech line(s) uncertain, at {', '.join(ts(s['start']) for s in un[:8])}{' ...' if len(un) > 8 else ''}")
    for s in E.get("subs", []): (ok if s["file"] else gap).append(f"Subtitle stream {s['stream']} ({s['codec']}) " + (f"extracted to embedded/{s['file']}." if s["file"] else "could not be turned into text."))
    for s in E.get("other", []): note.append(f"Stream {s['stream']} is {s['kind']} ({s['codec']}); " + (f"saved raw to embedded/{s['file']}, not interpreted." if s["file"] else "could not be saved, not interpreted."))
    return ok, note, todo, gap

def build(job):
    ev = events(job)
    jsave(job.p("timeline.json"), [dict(start=round(s, 3), end=round(e, 3), type=k, text=t) for s, e, k, t in ev])
    lines = [f"# Timeline: {Path(job.src).name}", "", f"Length {ts(job.duration)}. TEXT = read off the screen, CAMERA = how the view moves (measured), SEEN = Claude's notes from looking at the frames.", ""]
    post = jload(job.p("post.json"))
    if post: lines += ["## Post details", *[f"- {k}: {v}" for k, v in post.items() if v and k != "other_videos"], ""]
    todo = look_closer(job)
    if todo: lines += ["## Look closer (only where it matters for the question)", *[f"- {x}" for x in todo[:16]], *([f"- and {len(todo) - 16} more"] if len(todo) > 16 else []), "", "## What happens", ""]
    lines += [f"[{ts(s)}" + (f" - {ts(e)}" if e - s > .05 else "") + f"] {k}: {t}" for s, e, k, t in ev]
    job.p("timeline.md").write_text("\n".join(lines) + "\n")
    ok, note, todo, gap = coverage(job)
    md = [f"# Coverage: {Path(job.src).name}", ""]
    for h, L in (("Gaps", gap), ("Still to do", todo), ("Know this", note), ("Covered", ok)):
        if L: md += [f"## {h}", *[f"- {x}" for x in L], ""]
    job.p("COVERAGE.md").write_text("\n".join(md))
    return "\n".join(md)


# ---------- commands ----------
STAGES = [("frames", stage_frames), ("embedded", stage_embedded), ("text", stage_text), ("audio", stage_audio), ("sheets", stage_sheets)]
VERSION = 4                # raise when results change, so old folders are redone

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

def _audio_worker(out, share):
    global SHARE
    SHARE = share; stage_audio(Job(out), None)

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
    want = {n: VERSION for n, _ in STAGES}
    todo = [(n, f) for n, f in STAGES if a.force or state.get(n) != want[n]]
    def done(name): state[name] = want[name]; jsave(out / "state.json", state); build(job)
    snd = None
    if any(n == "audio" for n, _ in todo):          # sound runs alongside the frame scan
        (out / "audio.json").unlink(missing_ok=True); state.pop("audio", None)
        snd = get_context("spawn").Process(target=_audio_worker, args=(str(out), .5 if job.video and len(todo) > 1 else 1.0)); snd.start()
    try:
        for name, fn in todo:
            if name == "audio":                      # wait here: text reading and speech slow each other down
                snd.join()
                if snd.exitcode: log(f"audio stage FAILED (exit {snd.exitcode}); run the same command again to retry it")
                else: done("audio")
                if any("model missing" in p for T in jload(job.p("audio.json")) or [] for p in T["problems"]): state.pop("audio", None); jsave(out / "state.json", state)      # hear it again once the model is there
            else: log(f"{name} ..."); fn(job, a); done(name)
    finally:
        if snd and snd.is_alive(): snd.terminate()
    if todo: jsave(job.p("conflicts.json"), cross_check(job))
    print(build(job)); print(f"Output folder: {out.resolve()}")
    sh = [s["sheet"] for s in jload(job.p("sheets.json")) or []]; left = [n for n in sh if n not in (jload(job.p("review.json")) or {})]
    if sh and not left: return print("Every picture was viewed before and the notes are on the timeline (SEEN): read timeline.md, and open a strip or frame only for a new detail.")
    sh = left; print("Now read: timeline.md" + (" and every picture in sheets/: " + ", ".join(f"{n}.jpg" for n in sh) if sh else ""))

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
            im = cut_out(im, a.crop); suffix = "_crop"
            k = max(1, min(6, 1400 // max(im.size)))
            if k > 1: im = im.resize((im.width * k, im.height * k), Image.LANCZOS)
        o = d / f"f{n:07d}{suffix}.png"; im.save(o); print(f"{o.resolve()}  time {ts(fr[n]['t'])}  frame {n}")
    shutil.rmtree(tmp)

def cut_out(im, crop):
    x, y, w, h = (float(v) for v in crop.split(",")); W, H = im.size
    return im.crop((int(x * W), int(y * H), int(min(1, x + w) * W), int(min(1, y + h) * H)))

def cmd_strip(a):
    job = Job(a.dir); fr = job.frames(); d = job.p("zoom"); d.mkdir(exist_ok=True); s, e = parse_t(a.start), parse_t(a.end)
    ns, last = [], -1e9
    for f in fr:
        if s - 1e-4 <= f["t"] <= e + 1e-4 and (not a.fps or f["t"] - last >= 1 / a.fps - 1e-4): ns.append(f["n"]); last = f["t"]
    if not ns: die("no frames in that range")
    found = len(ns)
    if not a.fps and not a.all and found > 25: ns = [ns[round(i * (found - 1) / 19)] for i in range(20)]      # one sheet; the trace has every frame
    tmp = d / "new"; shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir(); extract(job, ns, tmp, "jpg")
    asp = job.video["width"] / job.video["height"]; zoom = ""
    if a.crop:
        for p in tmp.iterdir(): im = cut_out(Image.open(p), a.crop); asp = im.width / im.height; im.save(p, quality=95)
        zoom = "_" + a.crop.replace(",", "-")
    if a.per_sheet < len(ns) <= 1.25 * a.per_sheet: a.per_sheet = len(ns)          # a few frames over is no reason for a second sheet
    w, cols, _ = grid(min(a.per_sheet, len(ns)), asp); h = round(w / asp); talk = spoken(job); nxt = {n: fr[m]["t"] for n, m in zip(ns, ns[1:])}
    for k in range(0, len(ns), a.per_sheet):
        o = d / f"strip_{ns[k]:07d}-{ns[min(k + a.per_sheet, len(ns)) - 1]:07d}{zoom}.jpg"
        draw_sheet([(tmp / f"f{n:07d}.jpg", f"{ts(fr[n]['t'])} #{n}", fr[n]["cut"], talk(fr[n]["t"], nxt.get(n, fr[n]["t"] + .04))) for n in ns[k:k + a.per_sheet]], cols, w, h, o); print(o.resolve())
    shutil.rmtree(tmp); print(f"{len(ns)} frames" + ("" if a.fps else " (every frame in the range)" if len(ns) == found else f" of {found}, evenly spaced; --all shows every one, a shorter range shows more of it"))

def cmd_trace(a):
    """Motion trace of a stretch, every frame, optionally of one part of the picture or through a chosen point."""
    job = Job(a.dir); fr = job.frames(); d = job.p("zoom"); d.mkdir(exist_ok=True); s, e = parse_t(a.start), parse_t(a.end); ns = [f["n"] for f in fr if s - 1e-4 <= f["t"] <= e + 1e-4]
    if len(ns) < 3: die("fewer than 3 frames in that range")
    v = job.video; c = [float(x) for x in a.crop.split(",")] if a.crop else [0, 0, 1, 1]; w, h = c[2] * v["width"], c[3] * v["height"]; k = min(3.0, 640 / max(w, h)); W, H = (max(4 * BLOCK, round(z * k / BLOCK) * BLOCK) for z in (w, h))
    vf = f"select='between(n,{ns[0]},{ns[-1]})'," + (f"{job.vf_display()}," if job.vf_display() else "") + f"crop={max(2, round(w))}:{max(2, round(h))}:{round(c[0] * v['width'])}:{round(c[1] * v['height'])}:exact=1,scale={W}:{H}:flags=area"
    F = np.frombuffer(run_bytes(["ffmpeg", "-nostdin", "-v", "error", "-i", job.src, "-map", f"0:{v['index']}", "-vf", vf, *passthrough(), "-frames:v", len(ns), "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]), np.uint8); F = F[:len(F) // (W * H * 3) * W * H * 3].reshape(-1, H, W, 3)
    m = np.stack([np.zeros((H // BLOCK, W // BLOCK), np.uint8)] + [block_max(cv2.absdiff(p, q)) for p, q in zip(F, F[1:])]); t = np.array([fr[n]["t"] for n in ns[:len(F)]]); cut = np.array([fr[n]["cut"] for n in ns[:len(F)]]); cut[0] = False
    if a.at:                                            # both lines through one chosen point
        x, y = (min(.999, max(0, float(q))) for q in a.at.split(",")); T = trace_lanes([(i, cv2.imencode(".jpg", im)[1]) for i, im in enumerate(F)], m, cut, t, (int(y * m.shape[1]), int(x * m.shape[2])))
    else: T = trace_lanes([(i, cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 92])[1]) for i, im in enumerate(F)], m, cut, t)
    o = d / f"trace_{ns[0]:07d}-{ns[-1]:07d}{'_' + a.crop.replace(',', '-') if a.crop else ''}{'_at' + a.at.replace(',', '-') if a.at else ''}.jpg"
    draw_trace(job, T, s, min(e, t[-1] + .04), o, rows=2, dense=240, tall=2); print(o.resolve()); print(f"{len(F)} frames, none skipped")

def cmd_listen(a):
    job = Job(a.dir); s, e = parse_t(a.start), parse_t(a.end); idx = job.info["audio"][a.track - 1]
    x, _ = load_pcm(job, idx, s, e); x, _ = to_mono(x); x = x / max(1e-4, float(np.abs(x).max())) * .9
    L = Listener(); dur = len(x) / SR; W, _ = transcribe(L, x, [(0, dur)], diarize(x)) if dur <= 21 else transcribe(L, x, vad_segments(x), diarize(x))
    for w in to_lines(W): print(f"[{ts(s + w[0][1])} - {ts(s + w[-1][2])}] {w[0][5] or '?'}: " + " ".join(v[0] + ("(?)" if v[4] else "") for v in w))
    for q, r, G in (tag_sounds(x, len(x) / SR) or dict(events=[]))["events"]: print(f"[{ts(s + q)} - {ts(min(e, s + r))}] sound: " + (", ".join(f"{n} ({p:.2f})" for n, p in G[:4]) or "not recognised"))
    o = job.p("zoom"); o.mkdir(exist_ok=True); o = o / f"spectrum_{s:.2f}-{e:.2f}.png"
    run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", job.src, "-map", f"0:{idx}", "-af", f"aresample=async=1:first_pts=0,atrim={s}:{e}", "-f", "wav", o.with_suffix(".wav")])
    run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", o.with_suffix(".wav"), "-lavfi", "showspectrumpic=s=1400x500:scale=log", o]); print(o.resolve())

def timed(notes):
    """Notes split into (time, text) entries: each starts with a time, at the start of a line or a sentence."""
    out = []
    for x in re.split(r"\n+|(?<=[.;,!?])\s+(?=\d+:\d\d)", notes.strip()):
        m = re.match(r"[\s*-]*(\d+:\d\d(?:\.\d+)?)", x)
        if m or not out: out.append([parse_t(m[1]) if m else 0.0, x.strip(" -*")])
        else: out[-1][1] += " " + x.strip()
    return out

def undescribed(job, notes):
    """Shots, and long stretches (6 s where something moves by itself, else 12 s), that no time or shot number in the notes falls into."""
    own = {round(p, 1): z for p, _, z, _ in (jload(job.p("frames.json")) or {}).get("own", [])}
    fr, end = job.frames(), (jload(job.p("frames.json")) or {}).get("end", 0); starts = [0.0] + [f["t"] for f in fr if f["cut"]]; said = set()
    for m in re.finditer(r"\bs(\d+)(?:\s*(?:-|to|\u2013)\s*s?(\d+))?\b", notes): said |= set(range(int(m[1]), int(m[2] or m[1]) + 1))
    span = [(parse_t(m[1]), parse_t(m[2])) for m in re.finditer(r"(\d+:\d\d(?:\.\d+)?)\s*(?:-|to|\u2013)\s*(\d+:\d\d(?:\.\d+)?)", notes)]
    t = [parse_t(x) for x in re.findall(r"\d+:\d\d(?:\.\d+)?", notes)]; whole = {parse_t(x) for x in re.findall(r"\d+:\d\d(?![.\d])", notes)}; out = []
    for k, (p, q) in enumerate(zip(starts, starts[1:] + [end]), 1):
        if q - p < .25: continue
        inside = sorted(x for x in t if p - .12 <= x < q - .02 or x in whole and int(p) == x and sum(int(z) == x for z in starts) == 1)          # "0:12" may stand for a cut at 0:12.7
        quick = q - p < 1 and any(u - .15 <= p and q <= v + 1 for u, v in span)                       # a burst of quick shots may share one entry
        if not inside and not quick and k not in said: out.append(f"s{k} {ts(p)[:-2]}-{ts(q)[:-2]}")
        elif q - p > (most := 6 if own.get(round(p, 1), 0) >= .4 else 12):
            e = [p, *inside, q]; out += [f"{ts(u)[:-4]}-{ts(v)[:-4]} (what happens step by step?)" for u, v in zip(e, e[1:]) if v - u > most]
    return out

def unsaid_text(job, notes):
    """Lettering that was read with certainty, is not a caption of the speech, and is nowhere in the notes: [(time, text)]."""
    words = lambda t: re.findall(r"[a-z0-9$%']+", t.lower()); have = set(words(notes)); talk = [(S["start"], S["end"], set(words(S["text"]))) for A in jload(job.p("audio.json")) or [] for S in A["speech"]]; out, had = [], set()
    for L in (jload(job.p("text.json")) or {}).get("lines", []):
        w = [x for x in words(L["text"]) if len(x) > 2]; key = flat(L["text"])
        if L["score"] < .93 or junk(L) or "part_of" in L or L["end"] - L["start"] < .5 or not w or key in had: continue
        if L["box"][3] - L["box"][1] < .025: continue                                                    # small print stays on the timeline
        if sum(any(x in t for p, q, t in talk if p < L["end"] + 1.5 and q > L["start"] - 1.5) for x in w) >= .6 * len(w): continue
        if sum(x in have for x in w) < .5 * len(w): out.append((L["start"], L["text"])); had.add(key)
    return out

ACTS = r"\b(?:glid|sweep|orbit|camera|go(?:es|ing)?\b|com(?:e|es|ing)\b|head(?:s|ing)\b|walk|wad|run|ran\b|jog|skat|ski(?:s|es)?\b|rid(?:e|ing)|driv|fl(?:y|ies|ew)|swim|crawl|danc|step|mov|turn|spin|rotat|roll|rais|lift|lower|swing|sway|wav(?:e|ing)|reach|pull|push|throw|toss|catch|pass|cross|slid|drop|fall|jump|leap|hop|climb|shak|nod|point|open|clos(?:e|es|ing)\b|pour|cut(?:s|ting)|stir|pick|put|plac|grab|tak|giv|hand(?:s|ing)\b|bend|lean|kneel|crouch|rise|stand(?:s|ing) up|sit(?:s|ting) down|hug|kiss|clap|play|typ|writ|draw|press|tap|scroll|swip|enter|leav|exit|approach|follow|chas|fight|hit|kick|punch|bounc|flash|blink|grow|shrink|appear|vanish|disappear|zoom|pan|gestur|strok|unbox|join|fix|attach|remov|sip|drink|eat|bit|chew|laugh|sing|speak|talk|say|smil)"

VAGUE = r"\b(?:handl(?:e|es|ing)\b|work(?:s|ing)? (?:on|at|with|away)|manipulat|fiddl|tinker|sort(?:s|ing) through|adjust|do(?:es|ing) something|interact|busy with|demonstrat|operat|uses? (?:a|the|his|her|their|both|one)\b|using\b)"

def static_claims(job, notes):
    """Shots to look at again: notes without any movement although the pictures show some, and notes with a word that hides what is being done.
    [(start, end, box, note)]; a hidden action gets two rows of pictures."""
    L = timed(notes); out = []
    for p, q, z, box in (jload(job.p("frames.json")) or {}).get("own", []):
        near_ = [(t, x) for t, x in L if p - .12 <= t < q - .02 or t == int(p)]
        for k, (t, x) in enumerate(near_):
            if re.search(VAGUE, x, re.I):
                a, b = max(p, t), min(q, near_[k + 1][0] if k + 1 < len(near_) else q, max(p, t) + 6)
                if b - a > .4: out += [(z + 20, a, (a + b) / 2, box, x), (z + 19.99, (a + b) / 2, b, box, x)]
        own = [x for t, x in L if p - .12 <= t < q - .02 or t == int(p)]
        if own and z >= .4 and not any(re.search(ACTS, re.sub(r"(?:snow|rain|water|leaves)\w* (?:is |are )?falling|falling (?:snow|rain|leaves)", "", x, flags=re.I), re.I) for x in own): out.append((z, p, q, box, own[0]))
    return [x[1:] for x in sorted(sorted(out, key=lambda x: -x[0])[:8], key=lambda x: x[1])]

def check_sheet(job, C):
    """One row of five pictures, first to last, for each shot in question, cut to where the movement is."""
    fr = job.frames(); T = np.array([f["t"] for f in fr]); pick = [[int(np.searchsorted(T, p + (q - p) * k)) for k in (.03, .27, .5, .73, .96)] for p, q, *_ in C]; tmp = job.p("zoom", "new"); shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir(parents=True)
    ns = sorted({min(n, len(T) - 1) for r in pick for n in r}); extract(job, ns, tmp, "jpg"); items = []
    for (p, q, box, _), r in zip(C, pick):
        x, y, w, h = box; W, H = max(w * 1.15, .4), max(h * 1.15, .4); W = H = min(1, max(W, H)); x0, y0 = min(max(x + w / 2 - W / 2, 0), 1 - W), min(max(y + h / 2 - H / 2, 0), 1 - H)
        items += [(cut_out(Image.open(tmp / f"f{min(n, len(T) - 1):07d}.jpg"), f"{x0},{y0},{W},{H}"), ts(T[min(n, len(T) - 1)]), k == 0) for k, n in enumerate(r)]
    asp = job.video["width"] / job.video["height"]; w = int(min(384, 1490 / len(C) * asp)); o = job.p("zoom", "check.jpg"); draw_sheet(items, 5, w, round(w / asp), o); shutil.rmtree(tmp); return o

def cmd_seen(a):
    job = Job(a.dir); sh = [s["sheet"] for s in jload(job.p("sheets.json")) or []]; names = sh if a.sheet in ("all", "more") else [a.sheet]
    if not set(names) <= set(sh): die(f"no {a.sheet}; the sheets are {', '.join(sh)}")
    if len(a.notes.split()) < 5: die("write down what the sheet shows, not just that it was viewed")
    rv = jload(job.p("review.json")) or {}
    if a.sheet == "more" and rv:                                                    # a line with the same time replaces the old one
        new = timed(a.notes); a.notes = "\n".join(x for _, x in sorted([v for v in timed("\n".join(dict.fromkeys(rv.values()))) if not any(abs(v[0] - t) < .06 for t, _ in new)] + new, key=lambda v: v[0]))
    rv.update({n: a.notes for n in names}); jsave(job.p("review.json"), rv); build(job)
    left = [s for s in sh if s not in rv]
    if left: return print(f"{len(rv)} of {len(sh)} sheets viewed; next: {job.p('sheets', left[0] + '.jpg').resolve()}")
    every = "\n".join(dict.fromkeys(rv.values())); miss = undescribed(job, every) if job.video else []; add = 'vx seen <dir> more "<timed notes>"'
    if len(miss) > 3: return print(f"NOT DESCRIBED YET ({len(miss)}): {', '.join(miss)}. Go on with: {add}")
    once = job.p("zoom", "checked"); first = not once.exists() and bool(job.video); mute = unsaid_text(job, every) if first else []; C = static_claims(job, every) if first else []
    if miss: print(f"NOT DESCRIBED YET ({len(miss)}): {', '.join(miss)}.")
    if mute: print("LETTERING NOT IN YOUR NOTES: " + "; ".join(f'{ts(t)[:-2]} "{x[:60]}"' for t, x in mute[:24]) + (f"; and {len(mute) - 24} more on the timeline" if len(mute) > 24 else ""))
    if C:
        print(f"CHECK FOR MOVEMENT: in these shots something moves that your notes do not mention or do not name. Look at {check_sheet(job, C).resolve()} (rows in this order, first picture to last) and say exactly what is done:")
        for p, q, _, x in C: print(f"  {ts(p)[:-2]}-{ts(q)[:-2]}  you wrote: {x[:110]}")
    if first: once.parent.mkdir(exist_ok=True); once.write_text("")
    print(f"Add or correct all of this in one go (a line with the same time replaces the old one): {add}" if miss or mute or C else "All sheets viewed, every shot described.")

def cmd_status(a): print(build(Job(a.dir)))

def cmd_find(a):
    job = Job(a.dir); build(job); q = a.query.lower(); hits = [e for e in jload(job.p("timeline.json")) if q in e["text"].lower()]
    for e in hits: print(f"[{ts(e['start'])} - {ts(e['end'])}] {e['type']}: {e['text']}")
    print(f"{len(hits)} match(es)")

def main():
    P = argparse.ArgumentParser(prog="vx", description=__doc__); S = P.add_subparsers(required=True)
    def add(n, f, h): p = S.add_parser(n, help=h); p.set_defaults(f=f); return p
    p = add("run", cmd_run, "analyse a video file or link (re-running resumes)"); p.add_argument("video"); p.add_argument("-o", "--out")
    p.add_argument("--res", type=int, default=1080, help="for links: preferred picture size"); p.add_argument("--force", action="store_true")
    p = add("frame", cmd_frame, "exact full-resolution frame(s)"); p.add_argument("dir"); p.add_argument("at", nargs="+", help="time (75.2, 1:15.2) or #frame"); p.add_argument("--crop", help="x,y,w,h as fractions 0-1; small areas are enlarged")
    p = add("strip", cmd_strip, "contact sheet of a time range: every frame when short, else 20 evenly spaced"); p.add_argument("dir"); p.add_argument("start"); p.add_argument("end"); p.add_argument("--crop", help="x,y,width,height as fractions: enlarge one part, e.g. the hands"); p.add_argument("--fps", type=float); p.add_argument("--all", action="store_true", help="every frame, over as many sheets as it takes"); p.add_argument("--per-sheet", type=int, default=20)
    p = add("trace", cmd_trace, "motion trace of a time range: movement, loudness and speakers against time"); p.add_argument("dir"); p.add_argument("start"); p.add_argument("end"); p.add_argument("--crop", help="x,y,width,height as fractions: only this part"); p.add_argument("--at", help="x,y as fractions: where the two lines run")
    p = add("listen", cmd_listen, "second pass over a stretch of audio"); p.add_argument("dir"); p.add_argument("start"); p.add_argument("end"); p.add_argument("--track", type=int, default=1)
    p = add("seen", cmd_seen, "record what a contact sheet shows"); p.add_argument("dir"); p.add_argument("sheet", help="a sheet name, or: all"); p.add_argument("notes")
    p = add("status", cmd_status, "print the coverage report"); p.add_argument("dir")
    p = add("find", cmd_find, "search speech, text, sounds and notes"); p.add_argument("dir"); p.add_argument("query")
    a = P.parse_args(); a.f(a)

if __name__ == "__main__": main()
