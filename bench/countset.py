"""Fresh repetition clips with official counts.  countset.py get <name> <seed> <n> | make <name> | ask <name> [trace] | score <name>"""
import json, random, re, subprocess, sys; from pathlib import Path
import counts
B = Path(__file__).resolve().parent; what, name = sys.argv[1:3]; D = B / "data/countsets" / name; O = B / "work/countsets" / name; D.mkdir(parents=True, exist_ok=True); O.mkdir(parents=True, exist_ok=True)
if what == "get":
    from concurrent.futures import ThreadPoolExecutor
    used = {u.split("|", 1)[1] for u in json.loads((B / "data/real/used.json").read_text())} | set(json.loads((B / "data/counts/truth.json").read_text())) | {k for f in (B / "data/countsets").glob("*/truth.json") for k in json.loads(f.read_text())["ids"]}; H = counts.H
    P = sorted(p for p in counts.pool() if p[0] not in used and Path(p[0]).name not in used); random.Random(int(sys.argv[3])).shuffle(P); got = []
    def one(p): f = D / Path(p[0]).name; return p if f.exists() or any(subprocess.run(["curl", "-sfL", "-m", "60", "-o", str(f), H + d + p[0]]).returncode == 0 for d in ("public-dataset/", "self-collected/")) else None
    with ThreadPoolExecutor(6) as ex: got = [p for p in ex.map(one, P[:int(sys.argv[4])]) if p]
    (D / "truth.json").write_text(json.dumps(dict(ids=[p[0] for p in got], count=[p[1] for p in got], choices=[p[2] for p in got]))); print(len(got), "clips, of", len(P), "unused")
T = json.loads((D / "truth.json").read_text()); n = len(T["ids"])
if what == "make":
    sys.path.insert(0, str(B.parent / "skills/video-mode/scripts")); import vx, numpy as np
    from concurrent.futures import ProcessPoolExecutor
    def one(k):
        w = O / f"c{k:02d}.vx"; w.mkdir(exist_ok=True); vx.probe(str(D / Path(T["ids"][k]).name), w); j = vx.Job(w); meta, maps, _, whole, _, _, film = vx.scan(j); t = np.array([m[0] for m in meta]); fps = (len(t) - 1) / (t[-1] - t[0]); np.savez(w / "trace.npz", **vx.trace_lanes(film, maps, vx.find_cuts(whole, fps), t)); vx.draw_trace(j, np.load(w / "trace.npz"), 0.0, t[-1] + 1 / fps, O / f"trace_{k:02d}.jpg"); return k
    with ProcessPoolExecutor(3) as ex: print(len(list(ex.map(one, range(n)))), "made")
if what == "ask":
    how = re.search(r'"trace": "(.*?)", "still"', (B / "counttest.py").read_text(), re.S)[1].replace("\\'", "'")
    p = f"Pictures {O}/trace_00.jpg to trace_{n - 1:02d}.jpg. {how} In each clip a person or object repeats some movement. Read all {n} pictures (several per turn) and give for each how many times the main movement is done. End with one line of JSON only: " + '{"00": [3, 80], ...}: your count and how sure you are in percent.'
    r = subprocess.run(["claude", "-p", p, "--output-format", "json", "--strict-mcp-config", "--disable-slash-commands", "--tools", "Read", "--allowedTools", "Read", "--add-dir", str(O)], cwd=O, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=900); (O / "answer.json").write_text(r.stdout); print(json.loads(r.stdout).get("total_cost_usd"))
if what == "score":
    a = json.loads(re.findall(r"\{.*\}", json.loads((O / "answer.json").read_text())["result"], re.S)[-1]); R = [(T["count"][k], *a[f"{k:02d}"]) for k in range(n)]; ch = sum(min(T["choices"][k], key=lambda c: abs(c - R[k][1])) == R[k][0] for k in range(n))
    print(f"exact {sum(t == g for t, g, _ in R)}, within one {sum(abs(t - g) <= 1 for t, g, _ in R)}, right option {ch} of {n}; sure 80+: {sum(t == g for t, g, s in R if s >= 80)} of {sum(s >= 80 for *_, s in R)}", R)
