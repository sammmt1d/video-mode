"""Speech scoring that also works when people talk at once: every reference line is matched, in order, against the words heard
around its time; each heard word can be used once. missed = reference words not heard, false = heard words matching nothing."""
import re
from whisper_normalizer.english import EnglishTextNormalizer
N = EnglishTextNormalizer(); toks = lambda t: N(t).split()
FILL = set("uh um mm hmm mhm mm-hmm huh ah oh er erm hm mhmm uhhuh".split())
def lcs(a, b):
    n, m = len(a), len(b); D = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n):
        for j in range(m): D[i + 1][j + 1] = D[i][j] + 1 if a[i] == b[j] else max(D[i][j + 1], D[i + 1][j])
    i, j, out = n, m, []
    while i and j:
        if a[i - 1] == b[j - 1] and D[i][j] == D[i - 1][j - 1] + 1: out.append((i - 1, j - 1)); i -= 1; j -= 1
        elif D[i - 1][j] >= D[i][j - 1]: i -= 1
        else: j -= 1
    return out
def score(ref, words, slack=1.2):
    """ref: [{start,end,text}], words: [(text, start, end, stream)]"""
    H = []
    # normalise per stream in runs so "twenty five" and "25" compare equal
    for st in {w[3] for w in words}:
        run = sorted([w for w in words if w[3] == st], key=lambda w: w[1]); 
        for i in range(0, len(run), 12):
            part = run[i:i + 12]; t = toks(" ".join(w[0] for w in part))
            for k, x in enumerate(t):
                if x not in FILL: q = part[min(len(part) - 1, k * len(part) // max(1, len(t)))]; H.append([x, (q[1] + q[2]) / 2, st, False])
    H.sort(key=lambda h: h[1]); total = missed = 0; lost = []
    for r in sorted(ref, key=lambda r: r["start"] - r["end"]):
        t = [x for x in toks(r["text"]) if x not in FILL]; total += len(t)
        if not t: continue
        C = [h for h in H if r["start"] - slack <= h[1] <= r["end"] + slack and not h[3]]
        best = max([lcs(t, [h[0] for h in [h for h in C if st is None or h[2] == st]]) and (st, lcs(t, [h[0] for h in C if st is None or h[2] == st])) or (st, []) for st in [None, *{h[2] for h in C}]], key=lambda z: len(z[1]))
        L = [h for h in C if best[0] is None or h[2] == best[0]]; hit = {a for a, _ in best[1]}
        for _, b in best[1]: L[b][3] = True
        missed += len(t) - len(hit); lost += [x for i, x in enumerate(t) if i not in hit]
    false = [h[0] for h in H if not h[3]]
    return dict(words=total, missed=missed, false=len(false), missed_pct=round(100 * missed / max(1, total), 1), false_pct=round(100 * len(false) / max(1, total), 1), lost=lost, extra=false)
