"""Build the benchmark clips and their answer keys (work/clips/*.json). Deterministic: same seed, same clips."""
import json, random, re, subprocess, sys
from pathlib import Path
import cv2, numpy as np
from PIL import Image, ImageDraw, ImageFont

B = Path(__file__).parent; D = B / "data"; W = B / "work/clips"; W.mkdir(parents=True, exist_ok=True)
MAN = json.loads((D / "manifest.json").read_text()); SR = 16000
F = lambda s: ImageFont.load_default(size=s)

def pcm(name):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(D / name), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True)
    return np.frombuffer(r.stdout, np.float32).copy()

def rms(x): return float(np.sqrt(np.mean(x ** 2)) + 1e-9)
def norm(x, db=-23): return x * (10 ** (db / 20) / rms(x))

def save(name, truth, frames=None, size=None, fps=30, audio=None, crf=23):
    out = W / (name + (".mp4" if frames else ".m4a")); inp = []
    if audio is not None:
        wav = W / (name + ".wav"); (np.clip(audio, -1, 1) * 32767).astype("<i2").tofile(wav); inp = ["-f", "s16le", "-ar", str(SR), "-ac", "1", "-i", str(wav)]
    if frames:
        p = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}", "-r", str(fps), "-i", "-", *inp,
                              "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", str(out)], stdin=subprocess.PIPE)
        for f in frames: p.stdin.write(np.ascontiguousarray(f).tobytes())
        p.stdin.close(); p.wait()
    else: subprocess.run(["ffmpeg", "-y", "-v", "error", *inp, "-c:a", "aac", "-b:a", "128k", str(out)], check=True)
    if audio is not None: wav.unlink()
    truth.update(file=out.name, fps=fps); (W / f"{name}.json").write_text(json.dumps(truth, indent=1, ensure_ascii=False)); print("made", out.name, flush=True)

def texture(w, h, seed, rough=6):
    """Busy, natural-looking background, larger than the frame so the camera can pan over it."""
    r = np.random.default_rng(seed); im = np.zeros((h, w, 3), np.float32)
    for o in range(rough):
        n = 3 * 2 ** o; im += cv2.resize(r.random((n, max(2, n * w // h), 3), np.float32), (w, h), interpolation=cv2.INTER_CUBIC) / (1.5 ** o)
    im = (im - im.min()) / (im.max() - im.min()); return (40 + im * 170).astype(np.uint8)

# ---------- picture ----------
def flash():
    """Vertical clip, camera always moving, with things that appear for only a few frames."""
    w, h, fps, N = 1080, 1920, 30, 600; bg = texture(w + 700, h + 200, 1); rnd = random.Random(7); ev = []
    def add(kind, a, n, **k): ev.append(dict(kind=kind, a=a, b=a + n - 1, **k))
    for a, t in ((71, "SECRET ORBIT 58"), (263, "LOOK BEHIND YOU"), (451, "PASSWORD FINCH")): add("full_flash", a, 1, text=t)
    for a, n, t, xy, s in ((40, 1, "K7Q2 LIME", (620, 300), 60), (118, 2, "RED DOOR 9", (90, 1500), 60), (170, 3, "NOT SPONSORED", (420, 900), 52), (222, 6, "USE CODE MAPLE", (120, 420), 48),
                           (330, 1, "GATE 41 WEST", (300, 1250), 70), (395, 2, "TURN LEFT NOW", (500, 620), 56), (520, 3, "BLUE HERON", (160, 1100), 64)): add("overlay", a, n, text=t, xy=xy, size=s)
    for a, n, t, xy, s in ((290, 30, "terms apply until 14 March", (640, 1860), 26), (480, 24, "filmed in Oslo", (60, 1840), 22)): add("small_text", a, n, text=t, xy=xy, size=s)
    for a, c in ((145, (255, 40, 40)), (365, (40, 255, 90))): add("fast_object", a, 5, color=c)
    for a, xy in ((200, (820, 1300)), (560, (240, 700))): add("small_object", a, 30, xy=xy)
    def gen():
        for n in range(N):
            x = int(350 + 340 * np.sin(n / 45)); y = int(100 + 90 * np.sin(n / 31)); im = Image.fromarray(bg[y:y + h, x:x + w]); d = ImageDraw.Draw(im)
            for e in ev:
                if not e["a"] <= n <= e["b"]: continue
                k = e["kind"]
                if k == "full_flash": d.rectangle((0, 0, w, h), fill=(250, 250, 250)); d.text((130, 900), e["text"], font=F(88), fill=(10, 10, 10))
                elif k == "overlay": b = d.textbbox(e["xy"], e["text"], font=F(e["size"])); d.rectangle((b[0] - 14, b[1] - 10, b[2] + 14, b[3] + 10), fill=(15, 15, 15)); d.text(e["xy"], e["text"], font=F(e["size"]), fill=(255, 255, 255))
                elif k == "small_text": d.text(e["xy"], e["text"], font=F(e["size"]), fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
                elif k == "fast_object": i = n - e["a"]; d.ellipse((60 + i * 210, 760, 180 + i * 210, 880), fill=e["color"])
                elif k == "small_object": d.ellipse((*e["xy"], e["xy"][0] + 26, e["xy"][1] + 26), fill=(255, 0, 255))
            yield im
    save("flash", dict(events=ev, about="fast details over a moving camera"), gen(), (w, h), fps)

def screen():
    """Desktop recording: typing, a brief dialog, small state changes on a still page."""
    w, h, fps, N = 1920, 1080, 30, 900; ev = []
    lines = ["import weather", "city = 'Lisbon'", "limit = 37", "for day in range(5):", "    print(weather.get(city, day))", "# TODO rename limit to cap"]
    for i, t in enumerate(lines): ev.append(dict(kind="typed_line", a=60 + i * 90 + len(t) * 2, b=N - 1, text=t))
    ev += [dict(kind="popup", a=300, b=308, text="Unsaved changes"), dict(kind="popup", a=640, b=645, text="Build failed: exit 3"),
           dict(kind="toggle", a=420, b=N - 1, xy=(1700, 40)), dict(kind="small_number", a=510, b=N - 1, text="Ln 42"), dict(kind="small_number", a=700, b=N - 1, text="Ln 43")]
    def gen():
        for n in range(N):
            im = Image.new("RGB", (w, h), (30, 31, 36)); d = ImageDraw.Draw(im); d.rectangle((0, 0, w, 70), fill=(45, 47, 55)); d.text((30, 20), "editor - forecast.py", font=F(24), fill=(200, 200, 200))
            for i, t in enumerate(lines):
                k = max(0, min(len(t), (n - 60 - i * 90) // 2)); d.text((80, 130 + i * 48), t[:k], font=F(28), fill=(220, 225, 235))
                if 0 < k < len(t) and n % 30 < 15: x = d.textlength(t[:k], font=F(28)); d.rectangle((82 + x, 132 + i * 48, 85 + x, 162 + i * 48), fill=(255, 255, 255))
            d.ellipse((1700, 25, 1720, 45), fill=(220, 60, 60) if n < 420 else (60, 200, 90))
            d.text((1780, 1046), "Ln 41" if n < 510 else "Ln 42" if n < 700 else "Ln 43", font=F(18), fill=(170, 170, 170))
            for e in ev:
                if e["kind"] == "popup" and e["a"] <= n <= e["b"]: d.rectangle((700, 450, 1220, 600), fill=(240, 240, 240)); d.text((740, 500), e["text"], font=F(34), fill=(20, 20, 20))
            yield im
    save("screen", dict(events=ev, about="screen recording"), gen(), (w, h), fps)

def game():
    """60 fps side-scroller look: constant motion, a changing score, brief pop-ups, a health drop."""
    w, h, fps, N = 1280, 720, 60, 1200; bg = texture(w * 4, h, 3); rnd = random.Random(3); ev = []; score, marks = 100, [(0, 100)]
    for a in range(90, N - 60, 97): score += rnd.choice([10, 25, 50]); marks.append((a, score))
    for i, (a, s) in enumerate(marks): ev.append(dict(kind="score", a=a, b=(marks[i + 1][0] if i + 1 < len(marks) else N) - 1, text=f"SCORE {s}"))
    for a, t in ((200, "+50 XP"), (470, "CRITICAL HIT"), (733, "KEY FOUND"), (1010, "LOW AMMO")): ev.append(dict(kind="popup", a=a, b=a + 17, text=t))
    ev.append(dict(kind="health", a=600, b=N - 1, xy=(40, 90)))
    def gen():
        for n in range(N):
            x = n * 3 % (w * 3); im = Image.fromarray(bg[:, x:x + w]); d = ImageDraw.Draw(im); d.rectangle((580, 430 + int(30 * np.sin(n / 9)), 640, 520), fill=(240, 200, 40))
            s = [v for a, v in marks if a <= n][-1]; d.text((40, 30), f"SCORE {s}", font=F(34), fill=(255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0))
            d.rectangle((40, 90, 40 + (200 if n < 600 else 90), 106), fill=(230, 40, 40))
            for e in ev:
                if e["kind"] == "popup" and e["a"] <= n <= e["b"]: d.text((520, 340 - (n - e["a"]) * 2), e["text"], font=F(38), fill=(120, 255, 120), stroke_width=3, stroke_fill=(0, 0, 0))
            yield im
    save("game", dict(events=ev, about="gameplay"), gen(), (w, h), fps)

def sync():
    """A white square and a beep start on the same frame, at irregular times."""
    w, h, fps, N = 640, 360, 30, 600; at = [47, 133, 201, 322, 415, 538]; bg = texture(w, h, 9); a = np.random.default_rng(1).normal(0, 3e-4, N * SR // fps).astype(np.float32)
    for f in at: i = f * SR // fps; t = np.arange(SR // 5) / SR; a[i:i + len(t)] += .4 * np.sin(2 * np.pi * 1000 * t)
    def gen():
        for n in range(N):
            im = Image.fromarray(bg); 
            if any(f <= n < f + 6 for f in at): ImageDraw.Draw(im).rectangle((250, 110, 390, 250), fill=(255, 255, 255))
            yield im
    save("sync", dict(events=[dict(kind="beep_flash", a=f, b=f + 5) for f in at], beeps=[f / fps for f in at]), gen(), (w, h), fps, a)

# ---------- sound ----------
def camera():
    """Two-second shots, each with one known camera move (as seen on screen) and, in some, something moving the other way."""
    w, h, n = 960, 540, 60; T = []; plan = ["still", "right", "left", "up", "down", "in", "out", "clockwise", "anticlockwise", "still", "right", "left", "in"]
    def frames():
        for i, m in enumerate(plan):
            big = texture(1920, 1080, 40 + i, 8); busy = i >= 9; T.append(dict(start=round(i * n / 30, 3), end=round((i + 1) * n / 30, 3), move=m, busy=busy))
            for k in range(n):
                t = k / (n - 1); x, y, z, r = 960, 540, 1.0, 0
                if m in ("right", "left"): x += (t - .5) * 360 * (1 if m == "right" else -1)
                if m in ("up", "down"): y += (t - .5) * 240 * (1 if m == "down" else -1)
                if m in ("in", "out"): z = 1 + .35 * (t if m == "in" else 1 - t)
                if m.endswith("clockwise"): r = 14 * (t - .5) * (1 if m == "clockwise" else -1)
                M = cv2.getRotationMatrix2D((x, y), r, z); M[:, 2] += (w / 2 - x, h / 2 - y); f = cv2.warpAffine(big, M, (w, h))          # a camera turning clockwise makes the scene turn the other way
                if busy: cv2.rectangle(f, (int(100 + (1 - t) * 500), 150), (int(330 + (1 - t) * 500), 480), (30, 60, 200), -1)
                yield f
    save("camera", dict(moves=T, events=[]), frames(), (w, h))

def lay(items, gap=.7, lead=.5):
    """Put utterances one after another; returns the track and [(start, end, item)]."""
    t, parts, truth = lead, [np.zeros(int(lead * SR), np.float32)], []
    for it in items:
        x = norm(pcm(it["file"])); parts += [x, np.zeros(int(gap * SR), np.float32)]; truth.append(dict(start=round(t, 3), end=round(t + len(x) / SR, 3), text=it["text"], speaker=it.get("speaker"))); t += len(x) / SR + gap
    return np.concatenate(parts), truth

def pink(n, seed):
    f = np.fft.rfft(np.random.default_rng(seed).normal(size=n)); f /= np.maximum(1, np.sqrt(np.arange(len(f)))); return np.fft.irfft(f, n).astype(np.float32)

def speech(held=False):
    """Eleven LibriSpeech readers under different recording conditions. Held-out clips use other sentences and noise."""
    by, tag, sd = {}, "_held" if held else "", 50 if held else 0
    for u in MAN["libri"]: by.setdefault(u["speaker"], []).append(u)
    sp = [s for s in by.values() if len(s) > 1]; first, other = [s[held] for s in sp], [s[not held] for s in sp]
    x, t = lay(first)
    if not held: save("speech_clean", dict(speech=t), audio=x)
    save("speech_noise" + tag, dict(speech=t), audio=x + norm(pink(len(x), sd + 2), -23 - 5))          # 5 dB above steady noise
    bab = sum(np.resize(norm(pcm(u["file"])), len(x)) for u in other[:6]); save("speech_babble" + tag, dict(speech=t), audio=x + norm(bab, -23 - 10))   # 10 dB above a crowd
    save("speech_quiet" + tag, dict(speech=t), audio=norm(x, -52) + norm(pink(len(x), sd + 4), -75))
    f = np.fft.rfft(x); hz = np.fft.rfftfreq(len(x), 1 / SR); f[(hz < 300) | (hz > 3300)] = 0; ph = np.fft.irfft(f, len(x)).astype(np.float32)
    save("speech_phone" + tag, dict(speech=t), audio=np.clip(norm(ph, -10), -.25, .25) * .6)           # telephone band, clipped
    y, tt, pos = np.zeros(0, np.float32), [], .5                                                       # second voice starts part-way through the first
    for a, b in zip(first[:8:2], first[1:8:2]):
        p, q = norm(pcm(a["file"])), norm(pcm(b["file"]), -25); s2 = pos + .55 * len(p) / SR; end = max(pos + len(p) / SR, s2 + len(q) / SR); n = int((end + .8) * SR)
        y = np.pad(y, (0, max(0, n - len(y)))); i, j = int(pos * SR), int(s2 * SR); y[i:i + len(p)] += p; y[j:j + len(q)] += q
        tt += [dict(start=round(pos, 3), end=round(pos + len(p) / SR, 3), text=a["text"], speaker=a["speaker"]), dict(start=round(s2, 3), end=round(s2 + len(q) / SR, 3), text=b["text"], speaker=b["speaker"])]; pos = end + .8
    save("speech_overlap" + tag, dict(speech=tt), audio=y)

def accents(held=False):
    L = [u for v in MAN["accents"].values() for u in v[3 * held:3 * held + 3]]; x, t = lay(L, gap=.6)
    for u, v in zip(t, L): u["accent"] = v["accent"]
    cut = next(i for i, u in enumerate(t) if u["end"] > 176) if t[-1]["end"] > 176 else len(t)
    save("accents" + ("_held" if held else ""), dict(speech=t[:cut]), audio=x[:int((t[cut - 1]["end"] + .5) * SR)])

def meeting(held=False):
    """Real conversation: each person's own microphone, put back at its true time."""
    L = sorted(MAN["ami"]["held" if held else "dev"], key=lambda u: u["start"]); dens = lambda a: sum(u["end"] - u["start"] for u in L if u["start"] >= a and u["end"] < a + 110)
    t0 = max((u["start"] for u in L), key=dens) - .5; L = [u for u in L if u["start"] > t0 and u["end"] - t0 < 110.5]
    y = np.random.default_rng(6).normal(0, 1e-4, int((max(u["end"] for u in L) - t0 + .5) * SR)).astype(np.float32); T = []
    for u in L:
        x = pcm(u["file"]); i = int((u["start"] - t0) * SR); x = x[:len(y) - i]; y[i:i + len(x)] += x
        T.append(dict(start=round(u["start"] - t0, 2), end=round(u["end"] - t0, 2), text=u["text"], speaker=u["speaker"]))
    save("meeting" + ("_held" if held else ""), dict(speech=T), audio=norm(y, -24))

def sounds(held=False):
    x, ev, t, seen = [np.random.default_rng(5).normal(0, 2e-4, SR).astype(np.float32)], [], 1.0, {}
    for s in MAN["esc"]:
        k = seen[s["label"]] = seen.get(s["label"], -1) + 1
        if k // 2 != held: continue
        y = pcm(s["file"]); y = y[:int(3.4 * SR)]; on = np.flatnonzero(np.abs(y) > .1 * np.abs(y).max()); y = np.clip(norm(y[on[0]:], -26), -1, 1)
        x += [y, np.random.default_rng(len(ev)).normal(0, 2e-4, SR).astype(np.float32)]; ev.append(dict(start=round(t, 3), end=round(t + len(y) / SR, 3), label=s["label"])); t += len(y) / SR + 1
    save("sounds" + ("_held" if held else ""), dict(sounds=ev), audio=np.concatenate(x))

# ---------- everything together ----------
MIX = {5: (720, 1280, 30), 15: (1080, 1920, 60), 30: (1920, 1080, 24), 60: (1080, 1920, 30), 90: (1280, 720, 25), 120: (640, 480, 30), 180: (1920, 1080, 30)}
A, Z = "RED BLUE GREEN SILVER HIDDEN SECRET LUCKY FINAL BONUS NORTH SOUTH QUIET RAPID GOLDEN PAPER WINTER".split(), "FALCON BRIDGE TICKET GARDEN ROCKET HARBOR CANDLE MIRROR LADDER ENGINE PLANET BASKET TUNNEL MARKET".split()

def mix(dur, seed):
    """A clip of `dur` seconds: cuts between real film and moving textures, hand-held shake, spoken lines with captions, everyday
    sounds, and randomly planted brief, small, fast and subtle things. Everything is drawn from `seed`."""
    r, w0 = random.Random(seed * 1000 + dur), 0; w, h, fps = MIX[dur]; N = dur * fps; short = min(w, h); ev = []
    # shots
    cuts = [0]
    while cuts[-1] < N - 3 * fps: cuts.append(cuts[-1] + int(r.uniform(2, 9) * fps))
    cuts = [c for c in cuts if c < N - fps] + [N]; shots = []
    for i, (a, b) in enumerate(zip(cuts, cuts[1:])): shots.append(dict(a=a, b=b, film=r.random() < .5, at=r.uniform(20, 520 - (b - a) / fps), tex=r.randrange(10 ** 6), sp=r.uniform(.3, 3), ph=r.uniform(0, 6), shake=r.uniform(0, .004)))
    # sound: spoken lines and everyday noises, one after another, over a faint room tone
    pool = [u for u in MAN["libri"]] + [u for v in MAN["accents"].values() for u in v[3:]]; r.shuffle(pool); noises = MAN["esc"][:]; r.shuffle(noises)
    y = norm(pink(dur * SR, seed + dur), -58); t, sp, snd = .4, [], []
    while t < dur - 1.2:
        if r.random() < .7 and pool:
            u = pool.pop(); x = norm(pcm(u["file"]), r.uniform(-30, -20))
            if t + len(x) / SR > dur - .3:
                if len(pool) == 0 or dur - t < 3: break
                continue
            sp.append(dict(start=round(t, 3), end=round(t + len(x) / SR, 3), text=u["text"], speaker=str(u.get("speaker") or u["file"])))
        else:
            u = noises.pop(); x = pcm(u["file"])[:int(2.5 * SR)]; on = np.flatnonzero(np.abs(x) > .1 * np.abs(x).max()); x = np.clip(norm(x[on[0]:], -26), -1, 1); x = x[:max(0, int((dur - .1 - t) * SR))]
            if len(x) < SR // 2: break
            snd.append(dict(start=round(t, 3), end=round(t + len(x) / SR, 3), label=u["label"]))
        i = int(t * SR); y[i:i + len(x)] += x; t += len(x) / SR + r.uniform(.3, .9)
    # planted things: never two in the same place at the same time
    busy = []
    def spot(a, n, bw, bh, lo=.12, hi=.72):
        for _ in range(60):
            x, y_ = r.randint(int(.03 * w), max(int(.03 * w), int(.96 * w - bw))), r.randint(int(lo * h), int(hi * h))
            if not any(p <= a + n + fps // 3 and a <= q + fps // 3 and x < X1 + 10 and X0 < x + bw + 10 and y_ < Y1 + 10 and Y0 < y_ + bh + 10 for p, q, X0, Y0, X1, Y1 in busy): busy.append((a, a + n, x, y_, x + bw, y_ + bh)); return x, y_
    def when(n):
        s = r.choice([s for s in shots if s["b"] - s["a"] > n + 8]); return r.randint(s["a"] + 4, s["b"] - n - 4)
    word = lambda: f"{r.choice(A)} {r.choice(Z)} {r.randint(2, 99)}"
    for k in range(max(3, dur // 4)):
        kind = ["overlay", "small_text", "blip", "fast", "subtle"][k % 5]
        if kind == "overlay": n = r.choice([1, 1, 2, 3, 4]); sz = round(short * r.uniform(.045, .07)); txt = word(); bw = int(F(sz).getlength(txt)); a = when(n); p = spot(a, n, bw, sz * 1.3); e = dict(text=txt, size=sz)
        elif kind == "small_text": n = round(r.uniform(.6, 1.6) * fps); sz = max(13, round(short * r.uniform(.022, .028))); txt = word().lower(); bw = int(F(sz).getlength(txt)); a = when(n); p = spot(a, n, bw, sz * 1.3); e = dict(text=txt, size=sz)
        elif kind == "blip": n = r.randint(3, 15); sz = round(short * r.uniform(.02, .035)); a = when(n); p = spot(a, n, sz, sz); e = dict(size=sz, color=r.choice([(255, 0, 255), (0, 255, 255), (255, 230, 0), (255, 60, 30)]))
        elif kind == "fast": n = r.randint(4, 7); sz = round(short * .09); a = when(n); p = spot(a, n, w // 3, sz); e = dict(size=sz, color=r.choice([(255, 40, 40), (40, 255, 90), (60, 120, 255)]))
        else: n = round(r.uniform(.8, 2) * fps); sz = round(short * .05); a = when(n); p = spot(a, n, sz, sz); e = dict(size=sz, color=None)
        if p: ev.append(dict(kind=kind, a=a, b=a + n - 1, xy=p, **e))
    # captions follow the voice, three or four words at a time
    for u in sp:
        ws = u["text"].split(); g = [ws[i:i + 4] for i in range(0, len(ws), 4)]; t = u["start"]
        for q in g:
            d = (u["end"] - u["start"]) * len(q) / len(ws); a, b = round(t * fps), round((t + d) * fps) - 1; t += d; txt = " ".join(q); sz = round(short * .05)
            while F(sz).getlength(txt) > .92 * w: sz -= 1
            if b - a > fps // 5 and b < N: ev.append(dict(kind="caption", a=a, b=b, text=txt, size=sz, xy=(int((w - F(sz).getlength(txt)) / 2), int(.82 * h))))
    ev.sort(key=lambda e: e["a"]); cap = cv2.VideoCapture(str(D / "film/duck.mp4")); at = {}
    for e in ev:
        for n in range(e["a"], e["b"] + 1): at.setdefault(n, []).append(e)
    def gen():
        for s in shots:
            if s["film"]: cap.set(cv2.CAP_PROP_POS_MSEC, s["at"] * 1000); last, have = None, -1; k = max(w / 660, h / 440) * 1.03
            else: big = texture(int(w * 1.25), int(h * 1.25), s["tex"], 5)
            for n in range(s["a"], s["b"]):
                q = n - s["a"]; jx, jy = s["shake"] * short * np.sin(q * .9 + s["ph"]), s["shake"] * short * np.cos(q * .63)
                if s["film"]:
                    while have < int(q / fps * 29.97): ok, f = cap.read(); last = f[20:460, 30:690] if ok else last; have += 1
                    c = np.float32([[k, 0, w / 2 - 330 * k + jx], [0, k, h / 2 - 220 * k + jy]]); im = cv2.warpAffine(last, c, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)[:, :, ::-1]
                else: x = int(.125 * w * (1 + .9 * np.sin(q * s["sp"] / fps + s["ph"])) + jx); y_ = int(.125 * h * (1 + .9 * np.cos(q * s["sp"] / fps * .7)) + jy); im = big[y_:y_ + h, x:x + w]
                if n not in at: yield im; continue
                im = Image.fromarray(np.ascontiguousarray(im)); d = ImageDraw.Draw(im)
                for e in at[n]:
                    x, y_, z = *e["xy"], e["size"]; i = n - e["a"]
                    if e["kind"] == "overlay": b = d.textbbox((x, y_), e["text"], font=F(z)); d.rectangle((b[0] - 12, b[1] - 8, b[2] + 12, b[3] + 8), fill=(15, 15, 15)); d.text((x, y_), e["text"], font=F(z), fill=(255, 255, 255))
                    elif "text" in e: d.text((x, y_), e["text"], font=F(z), fill=(255, 255, 255), stroke_width=max(1, z // 14), stroke_fill=(0, 0, 0))
                    elif e["kind"] == "blip": d.ellipse((x, y_, x + z, y_ + z), fill=e["color"])
                    elif e["kind"] == "fast": m = i * (w // 3) // max(1, e["b"] - e["a"]); d.ellipse((x + m, y_, x + m + z, y_ + z), fill=e["color"])
                    else: p = np.asarray(im.crop((x, y_, x + z, y_ + z))).astype(int); im.paste(Image.fromarray(np.clip(p + 45, 0, 255).astype(np.uint8)), (x, y_)); d = ImageDraw.Draw(im)
                yield np.asarray(im)
    save(f"mix{dur}_{seed}", dict(events=ev, cuts=cuts[1:-1], film=[[s["a"], s["b"]] for s in shots if s["film"]], speech=sp, sounds=snd, about="everything together"), gen(), (w, h), fps, y)

if __name__ == "__main__":
    for n in sys.argv[1:] or "flash screen game sync speech accents meeting sounds".split():
        if n.startswith("mix"): d_, s_ = n[3:].split("_"); mix(int(d_), int(s_)); continue
        n, _, h = n.partition(":"); globals()[n](**({"held": True} if h else {}))
