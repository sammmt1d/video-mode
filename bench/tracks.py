"""Join the real recordings of realspeech.py into tracks of up to 150 s and run the whole sound stage on them:  tracks.py dev|held <out folder>
then: tracks.py score dev|held <out folder>"""
import json, sys, wave, subprocess, time, numpy as np
from pathlib import Path
from realspeech import D, SRC, edits
B = Path(__file__).resolve().parent
def make(part):
    o = D / part / "tracks"; o.mkdir(exist_ok=True); L = json.loads((D / part / "truth.json").read_text()); K = {}
    if (o / "truth.json").exists(): return json.loads((o / "truth.json").read_text())
    for k in SRC:
        cur, words, n = [], [], 0; items = [x for x in L if x["kind"] == k]
        for i, x in enumerate(items + [None]):
            a = np.frombuffer(wave.open(str(D / part / x["file"])).readframes(10 ** 9), np.int16) if x else None
            if cur and (x is None or sum(map(len, cur)) + len(a) > 150 * 16000):
                name = f"{k}{n}"; w = wave.open(str(o / f"{name}.wav"), "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(np.concatenate(cur).tobytes()); w.close(); K[name] = dict(kind=k, text=words); cur, words, n = [], [], n + 1
            if x: cur += [a, np.zeros(12800, np.int16)]; words.append(x["text"])
    (o / "truth.json").write_text(json.dumps(K)); return K
if __name__ == "__main__":
    if sys.argv[1] != "score":
        part, out = sys.argv[1:3]; K = make(part); Path(out).mkdir(parents=True, exist_ok=True); t0 = time.time(); s = 0
        for n in K: subprocess.run(["bash", str(B.parent / "skills/video-mode/scripts/vx"), "run", str(D / part / "tracks" / f"{n}.wav"), "-o", f"{out}/{n}.vx"], capture_output=True)
        s = sum(wave.open(str(D / part / "tracks" / f"{n}.wav")).getnframes() / 16000 for n in K); print(f"{part}: {len(K)} tracks, {s:.0f} s of sound in {time.time() - t0:.0f} s")
    else:
        from whisper_normalizer.english import EnglishTextNormalizer; N = EnglishTextNormalizer(); part, out = sys.argv[2:4]; K = make(part); w, n, f, bad = {k: 0 for k in SRC}, {k: 0 for k in SRC}, 0, 0
        for name, x in K.items():
            A = json.loads(Path(f"{out}/{name}.vx/audio.json").read_text())[0]; h = N(" ".join(q[0] for q in sorted((q for S in A["speech"] for q in S["words"]), key=lambda q: q[1]))).split(); r = N(" ".join(x["text"])).split(); w[x["kind"]] += edits(r, h); n[x["kind"]] += len(r); f += sum(len(S["doubtful"]) + len(S.get("other", [])) for S in A["speech"])
        print(f"{Path(out).name:12}", *(f"{k} {100 * w[k] / n[k]:.1f}" for k in SRC), f"ALL {100 * sum(w.values()) / sum(n.values()):.2f}% word errors; {f} of {sum(n.values())} words marked unsure")
