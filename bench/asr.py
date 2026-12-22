"""Compare speech engines on the benchmark tracks: word error rate and speed."""
import importlib.util as u, json, sys, time
from pathlib import Path
import numpy as np, jiwer, sherpa_onnx as so
from whisper_normalizer.english import EnglishTextNormalizer
B = Path(__file__).parent; N = EnglishTextNormalizer()
sp = u.spec_from_file_location("vx", B.parent / "skills/video-mode/scripts/vx.py"); vx = u.module_from_spec(sp); sp.loader.exec_module(vx)
def wer(ref, hyp): return 100 * jiwer.wer(N(ref), N(hyp) or "-")
def load(f):
    import subprocess
    return np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", f, "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], capture_output=True).stdout, np.float32).copy()
def parakeet(v="v2"):
    d = vx.MODELS / f"sherpa-onnx-nemo-parakeet-tdt-0.6b-{v}-int8"
    r = so.OfflineRecognizer.from_transducer(str(d / "encoder.int8.onnx"), str(d / "decoder.int8.onnx"), str(d / "joiner.int8.onnx"), str(d / "tokens.txt"), num_threads=4, model_type="nemo_transducer")
    def f(x, segs):
        out = []
        for a, b in segs:
            s = r.create_stream(); s.accept_waveform(16000, np.concatenate([x[int(max(0, a - .2) * 16000):int((b + .2) * 16000)], np.zeros(4000, np.float32)])); r.decode_stream(s); out.append(s.result.text)
        return " ".join(out)
    return f
def whisper():
    r = vx.recognizer("en")
    return lambda x, segs: " ".join(l[2] for a, b in segs for l in vx.transcribe(r, x, a, b)[0])
if __name__ == "__main__":
    E = {"parakeet": parakeet, "whisper": whisper}; e = E[sys.argv[1]]()
    for c in sys.argv[2:]:
        x = load(B / f"work/clips/{c}.m4a"); T = json.loads((B / f"work/clips/{c}.json").read_text())["speech"]; ref = " ".join(t["text"] for t in sorted(T, key=lambda t: t["start"]))
        seg = vx.vad_segments(x); L = [(s, z) for s, z in vx.vad_segments(vx.level(x)) if sum(max(0, min(z, q) - max(s, p)) for p, q in seg) < .2 * (z - s)]; seg = sorted(seg + L)
        t = time.time(); h = e(x, seg); print(f"{sys.argv[1]:9} {c:18} WER {wer(ref, h):5.1f}%  {time.time() - t:5.1f}s for {len(x) / 16000:.0f}s", flush=True)
        (B / f"work/asr_{sys.argv[1]}_{c}.txt").write_text(h)
