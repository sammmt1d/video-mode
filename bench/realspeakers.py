"""Who speaks when, on real YouTube recordings with human labels (VoxConverse, CC BY 4.0), cut to at most two minutes.
realspeakers.py get dev|held   -> data/voices/<part>/*.wav + truth.json   (dev from its development part, held from its test part; needs pyarrow)"""
import io, json, random, subprocess, sys
from pathlib import Path
B = Path(__file__).resolve().parent
def get(part, n=24, seed=7):
    import pyarrow.parquet as pq
    o = B / "data/voices" / part; o.mkdir(parents=True, exist_ok=True); r = random.Random(seed); L = []
    shard = {"dev": ("data/dev-00001-of-00005.parquet",), "held": ("data/test-00006-of-00011.parquet",)}[part]
    for s in shard:
        f = o / "shard.parquet"; f.exists() or subprocess.run(["curl", "-fsSL", "-o", str(f), f"https://huggingface.co/datasets/diarizers-community/voxconverse/resolve/main/{s}"], check=True)
        for b in pq.ParquetFile(f).iter_batches(4):
            for x in b.to_pylist():
                if len(L) == n: break
                T = sorted(zip(x["timestamps_start"], x["timestamps_end"], x["speakers"])); end = max(q for _, q, _ in T); best = None
                for _ in range(12):                                     # a stretch with several speakers, chosen by the labels only
                    d = r.choice((30, 60, 90, 120)); a = r.uniform(0, max(0, end - d)); C = [(max(p, a) - a, min(q, a + d) - a, w) for p, q, w in T if q > a and p < a + d]; t = {}
                    for p, q, w in C: t[w] = t.get(w, 0) + q - p
                    k = sum(v > 1.5 for v in t.values())
                    if k >= 2 and (best is None or k > best[0] or r.random() < .3): best = (k, a, d, C)
                if not best: continue
                k, a, d, C = best; name = f"c{len(L):02d}"; subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{a:.3f}", "-t", str(d), "-i", "-", "-ac", "1", "-ar", "16000", str(o / f"{name}.wav")], input=x["audio"]["bytes"], check=True)
                L.append(dict(name=name, seconds=min(d, end - a), speakers=k, turns=[[round(p, 3), round(q, 3), w] for p, q, w in C]))
    (o / "truth.json").write_text(json.dumps(L)); (o / "shard.parquet").unlink(); print(part, len(L), "clips; speakers", sorted(x["speakers"] for x in L), "seconds", round(sum(x["seconds"] for x in L)))
if __name__ == "__main__": get(sys.argv[2])
