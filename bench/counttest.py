"""Does a motion trace help counting? 20 clips with official counts; one fresh session sees only traces, another only stills.
counttest.py make | counttest.py ask trace|still | counttest.py score"""
import json, random, re, subprocess, sys; from pathlib import Path
B = Path(__file__).resolve().parent; D = B / "data/counts"; O = B / "work/counttest"; O.mkdir(parents=True, exist_ok=True); T = json.loads((D / "truth.json").read_text()); N = sorted(T); seen = {3, 17, 40, 66, 8, 25, 33, 51, 58, 74, 80, 88}
pick = random.Random(11).sample([i for i in range(len(N)) if i not in seen], 20)
if sys.argv[1] == "make":
    sys.path.insert(0, str(B.parent / "skills/video-mode/scripts")); import vx, numpy as np
    from concurrent.futures import ProcessPoolExecutor
    def one(k):
        i = pick[k]; w = O / f"c{k:02d}.vx"; w.mkdir(exist_ok=True); vx.probe(str(D / N[i]), w); j = vx.Job(w); meta, maps, bl, whole, mv, cam, film = vx.scan(j); t = np.array([m[0] for m in meta]); fps = (len(t) - 1) / (t[-1] - t[0]); cuts = vx.find_cuts(whole, fps); end = t[-1] + 1 / fps
        np.savez(w / 'trace.npz', **vx.trace_lanes(film, maps, cuts, t)); vx.draw_trace(j, np.load(w / 'trace.npz'), 0.0, end, O / f"trace_{k:02d}.jpg")
        n = 20; r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(D / N[i]), "-vf", f"fps={n / end:.5f},scale=380:-2,tile=5x4", "-frames:v", "1", "-q:v", "3", str(O / f"still_{k:02d}.jpg")]); return k, round(end, 1)
    with ProcessPoolExecutor(2) as ex: print(list(ex.map(one, range(20))))
elif sys.argv[1] == "ask":
    kind = sys.argv[2]; how = {"trace": "Each picture is a motion trace of one short clip with time running to the right, nothing left out. Lane 'up': one upright line of the picture, the same line of every frame side by side (height against time). Lane 'across': one level line (top of the lane = left edge of the picture). Lanes A and B, where present: an enlarged piece of a line through a small spot that keeps moving, such as a hand. The small picture shows where the lines run. A repeated movement is a repeated wave or bump: find the lane that shows it best and count its waves one by one with their times. Red marks are cuts or new line positions.", "still": "Each picture holds 20 evenly spaced stills of one short clip, in reading order."}[kind]
    p = f"Pictures {O}/{kind}_00.jpg to {kind}_19.jpg. {how} In each clip a person or object repeats some movement. Read all 20 pictures (several per turn) and give for each how many times the main movement is done. End with one line of JSON only: " + '{"00": [3, 80], ...}: your count and how sure you are in percent.'
    r = subprocess.run(["claude", "-p", p, "--output-format", "json", "--strict-mcp-config", "--disable-slash-commands", "--tools", "Read", "--allowedTools", "Read", "--add-dir", str(O)], cwd=O, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=900); (O / f"{kind}.json").write_text(r.stdout); print(kind, json.loads(r.stdout).get("total_cost_usd"))
else:
    for kind in ("trace", "still"):
        a = json.loads(re.findall(r"\{.*\}", json.loads((O / f"{kind}.json").read_text())["result"], re.S)[-1][json.loads((O / f"{kind}.json").read_text())["result"].count("\x00"):]); R = [(T[N[i]]["count"], *a[f"{k:02d}"]) for k, i in enumerate(pick)]; ch = [min(T[N[i]]["choices"], key=lambda c: abs(c - a[f"{k:02d}"][0])) == T[N[i]]["count"] for k, i in enumerate(pick)]
        print(kind, "exact", sum(t == g for t, g, _ in R), "within one", sum(abs(t - g) <= 1 for t, g, _ in R), "right option", sum(ch), "of", len(R), "| sure 80+:", sum(t == g for t, g, s in R if s >= 80), "of", sum(s >= 80 for *_, s in R), "|", [(t, g, s) for t, g, s in R])
