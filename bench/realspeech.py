"""Real recordings with human transcripts, for comparing speech engines.
realspeech.py get dev|held|held2|held3            40 recordings each from six sources, into data/speech/<part>/
realspeech.py run dev|held <engine>   parakeet | unified | cohere | qwen     -> data/speech/<part>/<engine>.json
realspeech.py score dev|held <engine> [<engine> ...]"""
import io, json, re, subprocess, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
B = Path(__file__).resolve().parent; D = B / "data/speech"; C = B / "data/cand"; S = "https://datasets-server.huggingface.co/"
SRC = {"meeting": ("hf-audio/open-asr-leaderboard", "ami_cleaned", "test"), "calls": ("hf-audio/open-asr-leaderboard", "earnings22", "test"), "youtube": ("hf-audio/open-asr-leaderboard", "gigaspeech_cleaned", "test"),
       "accents": ("edinburghcstr/edacc", "default", "test"), "phonemic": ("hf-audio/open-asr-leaderboard", "common_voice", "test"), "books": ("hf-audio/open-asr-leaderboard", "librispeech", "test.other")}
def get(u, tries=6):
    for i in range(tries):
        try: return urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "bench"}), timeout=60).read()
        except Exception:
            if i == tries - 1: raise
            time.sleep(2 ** i)
def fetch(part):
    o = D / part; o.mkdir(parents=True, exist_ok=True)
    def rows(k):
        ds, cfg, sp = SRC[k]; q = dict(dataset=ds, config=cfg, split=sp); n = json.loads(get(S + "size?" + urllib.parse.urlencode(dict(dataset=ds, config=cfg))))["size"]["splits"]; n = next(x["num_rows"] for x in n if x["split"] == sp); out = []
        for i in range(8):                                                 # eight places in the set, the held-out ones half way between
            at = int((i + {"dev": .25, "held": .75, "held2": .5, "held3": .05}[part]) * n / 8); R = json.loads(get(S + "rows?" + urllib.parse.urlencode(dict(q, offset=at, length=14))))["rows"]; kept = 0
            for r in R:
                r = r["row"]; t = r.get("text") or r.get("norm_text") or ""; a = r["audio"]; dur = r.get("audio_length_s") or r.get("duration") or 0
                if kept == 5 or len(re.findall(r"[a-zA-Z]+", re.sub(r"<[^>]*>", "", t))) < 5: continue
                f = o / f"{k}_{i}{kept}.wav"; f.exists() or subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", "-", "-ac", "1", "-ar", "16000", str(f)], input=get(a[0]["src"]), check=True); out.append(dict(file=f.name, kind=k, text=re.sub(r"<[^>]*>", " ", t))); kept += 1
        return out
    with ThreadPoolExecutor(3) as ex: L = [x for r in ex.map(rows, SRC) for x in r]
    (o / "truth.json").write_text(json.dumps(L, indent=0)); print(part, len(L), "recordings,", sum(len(x["text"].split()) for x in L), "words")
def engine(n, th):
    import sherpa_onnx as so; R = so.OfflineRecognizer
    if n == "parakeet": d = Path.home() / ".cache/video-mode/models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
    else: d = C / n
    f = lambda x: str(d / x)
    if n in ("parakeet", "unified", "ultra"): return R.from_transducer(encoder=f("encoder.int8.onnx"), decoder=f("decoder.int8.onnx"), joiner=f("joiner.int8.onnx"), tokens=f("tokens.txt"), num_threads=th, model_type="nemo_transducer")
    if n == "cohere": import cohere2; return cohere2.Listener(d, th)
    if n == "qwen": return R.from_qwen3_asr(conv_frontend=f("conv_frontend.onnx"), encoder=f("encoder.int8.onnx"), decoder=f("decoder.int8.onnx"), tokenizer=f("tokenizer"), num_threads=th)
def hear(R, a):
    if not hasattr(R, "create_stream"): return " ".join(w for w, _ in R(a))
    s = R.create_stream(); s.accept_waveform(16000, a); R.decode_stream(s); return s.result.text
def run(part, n, th=4):
    import numpy as np, wave
    R = engine(n, th); L = json.loads((D / part / "truth.json").read_text()); out, t0, sec = {}, time.time(), 0
    for x in L:
        w = wave.open(str(D / part / x["file"])); a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768; sec += len(a) / 16000; out[x["file"]] = hear(R, a)
    (D / part / f"{n}.json").write_text(json.dumps(out)); print(f"{n}: {sec:.0f} s of sound in {time.time() - t0:.0f} s", flush=True)
def edits(a, b):
    n, m = len(a), len(b); P = list(range(m + 1))
    for i in range(1, n + 1):
        Q = [i] + [0] * m
        for j in range(1, m + 1): Q[j] = min(P[j] + 1, Q[j - 1] + 1, P[j - 1] + (a[i - 1] != b[j - 1]))
        P = Q
    return P[m]
def score(part, *E):
    from whisper_normalizer.english import EnglishTextNormalizer; N = EnglishTextNormalizer(); L = json.loads((D / part / "truth.json").read_text()); H = {e: json.loads((D / part / f"{e}.json").read_text()) for e in E}; K = list(SRC)
    print(f"{'word error %':16}", *(f"{k:>9}" for k in K), "      all")
    def line(name, f):
        w, n = {k: 0 for k in K}, {k: 0 for k in K}
        for x in L: r = N(x["text"]).split(); w[x["kind"]] += f(x, r); n[x["kind"]] += len(r)
        print(f"{name:16}", *(f"{100 * w[k] / n[k]:9.1f}" for k in K), f"{100 * sum(w.values()) / sum(n.values()):9.2f}")
    for e in E: line(e, lambda x, r: edits(r, N(H[e][x["file"]]).split()))
    if len(E) > 1: line("best of each", lambda x, r: min(edits(r, N(H[e][x["file"]]).split()) for e in E))
if __name__ == "__main__": dict(get=fetch, run=run, score=score)[sys.argv[1]](*sys.argv[2:])
