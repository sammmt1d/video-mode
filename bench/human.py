"""Videos described fact by fact by people (CaReBench: events and objects; TUNA-Bench: camera, scene, action, attribute, with importance).
human.py draw <set> <seed> <n of each>     then blind.py prep, describe.py ask/grade, human.py show <set> <tag> [vNN ...]"""
import ast, json, random, subprocess, sys
from collections import defaultdict
from pathlib import Path
import importlib.util
if importlib.util.find_spec("pyarrow"): import real
R = Path(__file__).resolve().parent / "data/real"
if sys.argv[1] == "draw":
    st, seed, n = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]); V = R / st; V.mkdir(exist_ok=True); r = random.Random(seed); used = json.loads((R / "used.json").read_text()); src, key = {}, {}
    care = [("care", x["video"], [dict(fact=f, type=t) for t, k in (("event", "events"), ("object", "objects")) for f in (ast.literal_eval(x[k]) if isinstance(x[k], str) else x[k])]) for x in json.loads((R / "care.json").read_text())]
    tuna = [("tuna", x["video"], [dict(fact=e["content"], type=e["type"], weight=e["weight"]) for g in (ast.literal_eval(x["events"]) if isinstance(x["events"], str) else x["events"]) for e in g["visual_elements"]]) for x in json.loads((R / "tuna1k.json").read_text())]
    for L, url in ((care, "MCG-NJU/CaReBench/resolve/main/videos/videos.zip"), (tuna, "friedrichor/TUNA-Bench/resolve/main/videos.zip")):
        U = [real.H + url]; I = real.index(L[0][0], U); names = {str(Path(k).with_suffix("")): k for k in I if k.lower().endswith((".mp4", ".webm", ".mkv", ".avi", ".mov"))}; r.shuffle(L); left = n
        for s, v, F in L:
            stem = str(Path(v).with_suffix("")) if s == "care" else v; m = next((names[k] for k in names if k.endswith("/" + stem) or k == stem), None)
            if not left: break
            if not m or f"{s}|{v}" in used or not 8 <= len(F) <= 45: continue
            name = f"v{len(src):02d}"; f = V / f"{name}.mp4"; real.fetch(U, I[m], m, f); d = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)], capture_output=True, text=True).stdout or 0)
            if not 1 <= d <= 183: f.unlink(); continue
            src[name] = dict(source=s, id=v, seconds=round(d, 1)); key[name] = F; used.append(f"{s}|{v}"); left -= 1
    (V / "source.json").write_text(json.dumps(src)); (V / "questions.json").write_text(json.dumps({v: [] for v in src})); (R / "answers" / f"{st}.json").write_text(json.dumps(key)); (R / "used.json").write_text(json.dumps(used)); print(len(src), "videos,", sum(map(len, key.values())), "facts, seconds", sorted(x["seconds"] for x in src.values()))
else:
    st, tag = sys.argv[2:4]; K = json.loads((R / "answers" / f"{st}.json").read_text()); A = Path(__file__).resolve().parent / "work/real" / st / tag / "described"; C = defaultdict(lambda: [0, 0, 0]); miss = []; w = [0, 0]
    for v in [a for a in sys.argv[4:] if a[0] == "v"] or sorted(K):
        if not (A / f"{v}.grade.json").exists(): continue
        for f, g in zip(K[v], json.loads((A / f"{v}.grade.json").read_text())):
            ok = g["verdict"] == "covered"
            for k in (f["type"], "ALL"): C[k][0] += ok; C[k][1] += 1; C[k][2] += g["verdict"] == "contradicted"
            if "weight" in f: w[0] += ok * f["weight"]; w[1] += f["weight"]
            if not ok: miss.append((v, f["type"], f.get("weight", ""), g["verdict"], f["fact"], g.get("note", "")))
    for k, (a, b, c) in sorted(C.items(), key=lambda z: z[0] == "ALL"): print(f"{k:10} {a}/{b} = {100 * a / b:.0f}%   contradicted {c}")
    if w[1]: print(f"TUNA weighted by importance: {100 * w[0] / w[1]:.0f}%")
    if "-v" in sys.argv: [print(*m) for m in miss]
