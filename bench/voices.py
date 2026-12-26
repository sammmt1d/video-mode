"""Speaker separation on real recordings: voices.py prints <part> <model.onnx> [...]   caches voices and voiceprints;  voices.py score <part> <hop> ...
DER = share of speaking time that is missed, invented or given to the wrong person (no tolerance at the edges, people talking at once included)."""
import json, pickle, subprocess, sys, time, wave
from pathlib import Path
import numpy as np
B = Path(__file__).resolve().parent; D = B / "data/voices"; sys.path.insert(0, str(B.parent / "skills/video-mode/scripts")); import vx
SEG = vx.MODELS / "sherpa-onnx-pyannote-segmentation-3-0/model.onnx"
def load(part, n, phone=False):
    f = D / part / f"{n}.wav"
    if phone:
        g = D / part / f"{n}.phone.wav"
        if not g.exists():
            r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-af", "highpass=f=300,highpass=f=300,lowpass=f=3400,lowpass=f=3400", "-ar", "8000", "-c:a", "gsm", "-f", "gsm", "-"], capture_output=True).stdout
            if r: subprocess.run(["ffmpeg", "-v", "error", "-f", "gsm", "-i", "-", "-ar", "16000", str(g)], input=r)
            else: subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-af", "highpass=f=300,highpass=f=300,lowpass=f=3400,lowpass=f=3400,aresample=8000,aresample=16000", str(g)])
        f = g
    w = wave.open(str(f)); return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
def der(H, R, dur, step=.02):
    """(error seconds, speech seconds, seconds of one person alone given to the right person, seconds of one person alone)"""
    from scipy.optimize import linear_sum_assignment
    n = int(dur / step); a, b = sorted({w for *_, w in R}), sorted({w for *_, w in H}); A, Z = np.zeros((len(a), n), bool), np.zeros((max(1, len(b)), n), bool)
    for p, q, w in R: A[a.index(w), int(p / step):int(q / step)] = 1
    for p, q, w in H: Z[b.index(w), int(p / step):int(q / step)] = 1
    i, j = linear_sum_assignment(-(A.astype(int) @ Z.T.astype(int))); ok = sum((A[x] & Z[y]) for x, y in zip(i, j)); r, h = A.sum(0), Z.sum(0); one = r == 1
    return step * float((np.maximum(r, h) - ok).sum()), step * float(r.sum()), step * float((ok[one] > 0).sum()), step * float(one.sum())
if __name__ == "__main__":
    what, part = sys.argv[1:3]; T = json.loads((D / part / "truth.json").read_text())
    if what == "prints":
        for ph in (False, True):
            f = D / part / f"prints{'_phone' if ph else ''}.pkl"; C = pickle.loads(f.read_bytes()) if f.exists() else {}
            for t in T:
                x = load(part, t["name"], ph); c = C.setdefault(t["name"], {})
                if "parts" not in c: c["parts"], c["cuts"] = vx.voice_parts(x, SEG, 2)
                for m in sys.argv[3:]:
                    if Path(m).stem not in c: c[Path(m).stem] = vx.voice_prints(x, c["cuts"], m)
            f.write_bytes(pickle.dumps(C)); print(part, "phone" if ph else "clean", "done", flush=True)
    if what == "nemo":
        import nemo3; net = nemo3.Voices(B / "data/cand/sort/nemo3.onnx", 2); t0 = time.time()
        for ph in (False, True):
            f = D / part / f"nemo{'_phone' if ph else ''}.pkl"; f.write_bytes(pickle.dumps({t["name"]: net(load(part, t["name"], ph)).astype(np.float16) for t in T})); print("nemo", part, "phone" if ph else "clean", f"{time.time() - t0:.0f} s", flush=True)
    if what == "score":
        import nemo3
        for ph in (False, True):
            tag = "_phone" if ph else ""; C = pickle.loads((D / part / f"prints{tag}.pkl").read_bytes()) if (D / part / f"prints{tag}.pkl").exists() else {}; Z = pickle.loads((D / part / f"nemo{tag}.pkl").read_bytes()) if (D / part / f"nemo{tag}.pkl").exists() else {}
            def show(name, f):
                E = np.array([der(f(t), t["turns"], t["seconds"]) for t in T]); n = [len({w for *_, w in f(t)}) for t in T]; print(f"{'phone' if ph else 'clean'} {name:42} DER {100 * E[:, 0].sum() / E[:, 1].sum():5.1f}%  right person {100 * E[:, 2].sum() / E[:, 3].sum():5.1f}%  number of people right {sum(a == t['speakers'] for a, t in zip(n, T))}/{len(T)}", flush=True)
            for m in [k for k in next(iter(C.values()), {}) if k not in ("parts", "cuts")]:
                for near in [float(v) for v in sys.argv[3:]] or [.33]:
                    def f(t):
                        c = C[t["name"]]; k = [i for i, v in enumerate(c[m]) if v is not None]; return vx.who_is_who(np.zeros(int(t["seconds"] * 16000), np.int8), [c["parts"][i] for i in k], np.stack([c[m][i] for i in k]), 2, near) if k else []
                    show(f"{m[:34]} {near}", f)
            if Z:
                for on, gap in ((.5, 0), (.5, .3), (.4, .3), (.6, .3)): show(f"nemotron-3 on {on} gap {gap}", lambda t: nemo3.turns(Z[t["name"]], on, gap))
    if what == "final":                                  # the tool's own answer, whatever it uses
        for ph in (False, True):
            E = np.zeros(4); n = m = 0; t0 = time.time()
            for t in T: x = load(part, t["name"], ph); H = vx.diarize(x); E += der(H, t["turns"], t["seconds"]); n += len({w for *_, w in H}) == t["speakers"]; m += vx.muffled(x)
            print(f"{part} {'phone' if ph else 'clean'} DER {100 * E[0] / E[1]:.1f}%  right person {100 * E[2] / E[3]:.1f}%  count {n}/{len(T)}  taken for telephone {m}/{len(T)}  {time.time() - t0:.0f} s", flush=True)
