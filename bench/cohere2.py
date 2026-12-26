"""Cohere Transcribe 2 nano (Apache 2.0) on ONNX Runtime, greedy, with the certainty of every word."""
import re, numpy as np
from nemo3 import mel_bank, SR
class Listener:
    def __init__(self, d, threads=4, enc="cohere-encoder.int8.onnx", dec="cohere-decoder.int8.onnx"):
        import onnxruntime as ort; o = ort.SessionOptions(); o.intra_op_num_threads = threads; o.log_severity_level = 3; self.enc, self.dec = (ort.InferenceSession(f"{d}/{f}", o) for f in (enc, dec))
        self.tok = {}; [self.tok.__setitem__(int(i), t) for t, i in (l.rstrip("\n").rsplit(" ", 1) for l in open(f"{d}/tokens.txt", encoding="utf-8"))]; ids = {t: i for i, t in self.tok.items()}
        self.start = [ids[t] for t in ("\u2581", "<|startofcontext|>", "<|startoftranscript|>", "<|pnc|>", "<|verbatim|>", "<|en|>")]; self.shape = tuple(x if isinstance(x, int) else 1 for x in self.dec.get_inputs()[1].shape)
        w = np.zeros(512); w[56:456] = .5 - .5 * np.cos(2 * np.pi * np.arange(400) / 399); self.win = w; import nemo3; b = nemo3.bf16; nemo3.bf16 = lambda x: np.asarray(x, np.float32); self.bank = mel_bank(); nemo3.bf16 = b
    def mel(self, x):
        y = np.pad(np.append(x[:1], x[1:] - .97 * x[:-1]).astype(np.float64), 256); F = np.log((np.abs(np.fft.rfft(np.lib.stride_tricks.sliding_window_view(y, 512)[::160] * self.win, axis=1)) ** 2) @ self.bank.T + 2.0 ** -24); return ((F - F.mean(0)) / (F.std(0, ddof=1) + 1e-5)).astype(np.float32).T[None]
    def __call__(self, x):
        """[(word, log probability)]"""
        m = self.mel(np.asarray(x, np.float32)); ck, cv = self.enc.run(None, {"mel": m}); k = v = np.zeros(self.shape, np.float32); t, at, out = self.start, 0, []
        for _ in range(max(32, int(m.shape[2] / 100 * 12))):
            L, k, v = self.dec.run(None, dict(tokens=np.array([t]), in_n_layer_self_k_cache=k, in_n_layer_self_v_cache=v, n_layer_cross_k=ck, n_layer_cross_v=cv, offset=np.array(at))); at += len(t); z = L[0, -1]; i = int(z.argmax())
            if i == 3: break
            out.append((i, float(z[i] - z.max() - np.log(np.exp(z - z.max()).sum())))); t = [i]
        words, buf = [], b""
        for i, p in out:
            s = self.tok[i]
            if s.startswith("<|"): continue
            b_ = bytes([int(s[3:5], 16)]) if re.fullmatch(r"<0x[0-9A-F]{2}>", s) else s.replace("\u2581", " ").encode()
            if b_.startswith(b" ") or not words: words.append([b_.strip(), p])
            else: words[-1][0] += b_; words[-1][1] = min(words[-1][1], p)
        return [(w.decode("utf-8", "replace"), p) for w, p in words if w]
