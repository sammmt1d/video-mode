"""NVIDIA Nemotron-3 Diarization (streaming Sortformer v3) on ONNX Runtime: who speaks at every 10 ms, up to 8 people."""
import math, numpy as np
SR = 16000
def bf16(x): b = np.asarray(x, np.float32).view(np.uint32); return ((b + 0x7FFF + ((b >> 16) & 1)) & 0xFFFF0000).astype(np.uint32).view(np.float32)
def mel_bank(n_fft=512, n=128):
    lo, step = 1000.0 / (200 / 3), math.log(6.4) / 27; hz = lambda m: np.where(m < lo, m * 200 / 3, 1000 * np.exp((m - lo) * step)); top = lo + math.log(SR / 2 / 1000) / step
    p = hz(np.linspace(0, top, n + 2)); f = np.arange(n_fft // 2 + 1) * SR / n_fft; d = np.diff(p)
    return bf16(np.maximum(0, np.minimum((f - p[:-2, None]) / d[:-1, None], (p[2:, None] - f) / d[1:, None])) * (2 / (p[2:] - p[:-2]))[:, None])
def features(x):
    w = np.zeros(512, np.float32); w[56:456] = bf16(.5 - .5 * np.cos(2 * np.pi * np.arange(400) / 399)); y = np.append(x[:1], x[1:] - .97 * x[:-1]).astype(np.float32); y = np.pad(y, 256)
    n = (len(y) - 512) // 160 + 1; S = np.abs(np.fft.rfft(np.lib.stride_tricks.sliding_window_view(y, 512)[::160][:n] * w, axis=1)) ** 2; return np.log(S.astype(np.float32) @ mel_bank().T + 2.0 ** -24).astype(np.float32)
class Voices:
    N, CACHE, FIFO, CHUNK, RIGHT, MOVE = 8, 264, 40, 340, 40, 300
    def __init__(self, path, threads=2):
        import onnxruntime as ort; o = ort.SessionOptions(); o.intra_op_num_threads = threads; self.net = ort.InferenceSession(str(path), o); self.quiet = np.array([float(v) for v in self.net.get_modelmeta().custom_metadata_map["learnable_sil_emb"].split(",")], np.float32)
    def __call__(self, x):
        """[10 ms, 8 people]: how likely each is speaking."""
        F = features(x); n = len(F); out = []; cache, fifo = np.zeros((0, 512), np.float32), np.zeros((0, 512), np.float32); cp = None
        for a in range(0, n, self.CHUNK * 8):
            lc = min(1, a // 8); f = F[a - lc * 8:min(a + (self.CHUNK + self.RIGHT) * 8, n)]; c, q = len(cache), len(fifo)
            P, H, E, _ = self.net.run(["preds_diar", "preds_hires", "chunk_pre_encode_embs", "chunk_pre_encode_lengths"], dict(chunk=np.pad(f, ((0, -len(f) % 8), (0, 0)))[None], chunk_lengths=np.array([len(f)]), spkcache=cache[None], spkcache_lengths=np.array([c]), fifo=fifo[None], fifo_lengths=np.array([q]))); P, H, E = P[0], H[0], E[0]
            k = min(self.CHUNK, math.ceil(len(f) / 8) - lc); s = c + q + lc; out.append(H[s * 8:(s + k) * 8]); fifo = np.concatenate([fifo, E[lc:lc + k]]); fp = np.concatenate([P[c:c + q], P[s:s + k]])
            if len(fifo) > self.FIFO:
                m = min(max(self.MOVE, k + q - self.FIFO), len(fifo)); cache = np.concatenate([cache, fifo[:m]]); cp = None if cp is None else np.concatenate([cp, fp[:m]]); kept = fp[:m]; fifo, fp = fifo[m:], fp[m:]
                if len(cache) > self.CACHE: cp = np.concatenate([P[:c], kept]) if cp is None else cp; cache, cp = self.compress(cache, cp)
        return np.concatenate(out)[:n]
    def compress(self, E, P):
        """Keep the most telling moments of every speaker (NeMo's arrival-order speaker cache)."""
        n, per = len(E), self.CACHE // self.N - 1; lp, lq = np.log(np.maximum(P, .25)), np.log(np.maximum(1 - P, .25)); S = lp - lq + lq.sum(1, keepdims=True) - math.log(.5)
        S[(P <= .5) | ((S <= 0) & ((S > 0).sum(0) >= int(per * .5)))] = -np.inf; S[min(self.CACHE, n):] += .05
        for share, up in ((.75, 2), (1.5, 1)):
            top = np.argsort(-S, axis=0, kind="stable")[:int(per * share)]
            for s in range(self.N): S[top[:, s], s] -= up * math.log(.5)
        S = np.concatenate([S, np.full((1, self.N), np.inf)]); flat = S.T.ravel(); top = np.argsort(-flat, kind="stable")[:self.CACHE]; top = np.sort(np.where(np.isneginf(flat[top]), 10 ** 6, top)); t = top % (n + 1); off = (top == 10 ** 6) | (t >= n); t[off] = 0
        E2, P2 = E[t].copy(), P[t].copy(); E2[off] = self.quiet; P2[off] = 0; return E2, P2
def turns(p, on=.5, gap=0.0, least=0.0):
    """[(start, end, "S1")], speakers numbered in order of appearance."""
    out = []
    for s in range(p.shape[1]):
        t = np.flatnonzero(np.diff(np.pad((p[:, s] > on).astype(np.int8), 1))); L = []
        for a, b in zip(t[::2], t[1::2]):
            if L and (a - L[-1][1]) / 100 <= gap: L[-1][1] = b
            else: L.append([a, b])
        out += [(a / 100, b / 100, s) for a, b in L if (b - a) / 100 > least]
    return sorted(out)
