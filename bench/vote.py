"""How good is a vote between speech engines, and do disagreements show where the mistakes are?   vote.py dev|held A B [C]   (the first wins ties)"""
import difflib, json, sys
from realspeech import D, SRC, edits
from whisper_normalizer.english import EnglishTextNormalizer
N = EnglishTextNormalizer()
def slots(H):
    """Word columns: each engine's word (or None) side by side, aligned to the first engine."""
    base = H[0]; cols = [[w] for w in base]; gaps = {}
    for k, h in enumerate(H[1:], 1):
        for tag, a, b, c, d in difflib.SequenceMatcher(None, base, h, autojunk=False).get_opcodes():
            for i in range(a, b): cols[i] += [None] * (k - len(cols[i])); cols[i].append(h[c + i - a] if c + i - a < d and tag in ("equal", "replace") else None)
            if d - c > b - a:
                for j, w in enumerate(h[c + b - a:d]): g = gaps.setdefault((b, j), [None] * len(H)); g[k] = w
    out = []
    for i in range(len(cols) + 1):
        out += [g for (p, j), g in sorted(gaps.items()) if p == i]
        if i < len(cols): out.append(cols[i] + [None] * (len(H) - len(cols[i])))
    return out
def vote(col):
    n = {}; [n.__setitem__(w, n.get(w, 0) + 1) for w in col]; top = max(n.values()); return next(w for w in col if n[w] == top)
if __name__ == "__main__":
    part, *E = sys.argv[1:]; L = json.loads((D / part / "truth.json").read_text()); H = {e: json.loads((D / part / f"{e}.json").read_text()) for e in E}; K = list(SRC); W = {k: [0] * 6 for k in K}; caught = wrong = agree_wrong = agree = 0
    for x in L:
        r = N(x["text"]).split(); hs = [N(H[e][x["file"]]).split() for e in E]; C = slots(hs); v = [w for w in map(vote, C) if w]; w = W[x["kind"]]; w[0] += len(r); w[1] += edits(r, v)
        # the best that can be made by choosing the right word in every column: what a reader who knows the context could reach at most
        P = {0: 0}; m = len(r); INF = 10 ** 9; row = list(range(m + 1))
        for c in C:
            o = set(c); new = [min(row[0] + (None not in o), INF)] + [0] * m
            for j in range(1, m + 1): new[j] = min(row[j] + (None not in o), new[j - 1] + 1, row[j - 1] + (r[j - 1] not in o))
            row = new
        w[2] += row[m]
        S = difflib.SequenceMatcher(None, v, r, autojunk=False); ok = {i for a, b, n in S.get_matching_blocks() for i in range(a, a + n)}; i = 0
        for c in C:
            z = vote(c)
            if z is None: continue
            same = len(set(c)) == 1; agree += same; agree_wrong += same and i not in ok; wrong += i not in ok; caught += i not in ok and not same; i += 1
    print(f"{'+'.join(E):28}", *(f"{k:>9}" for k in K), "      all")
    for t, j in (("vote", 1), ("right word is among them", 2)): print(f"{t:28}", *(f"{100 * W[k][j] / W[k][0]:9.1f}" for k in K), f"{100 * sum(W[k][j] for k in K) / sum(W[k][0] for k in K):9.2f}")
    print(f"   where all agree ({agree} words) {100 * agree_wrong / agree:.1f}% wrong; {100 * caught / max(1, wrong):.0f}% of the wrong words are where they disagree")
