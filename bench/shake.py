"""Hand shake, calibrated on what people wrote about 60 TUNA videos: shake.py get | shake.py measure"""
import ast, json, random, re, subprocess, sys
from pathlib import Path
B = Path(__file__).resolve().parent; D = B / "data/shake"; D.mkdir(exist_ok=True)
if sys.argv[1] == "get":
    import real; from concurrent.futures import ThreadPoolExecutor
    U = [real.H + "friedrichor/TUNA-Bench/resolve/main/videos.zip"]; I = real.index("tuna", U); names = {str(Path(k).with_suffix("")): k for k in I if k.lower().endswith((".mp4", ".webm", ".mkv", ".avi", ".mov"))}; used = set(json.loads((real.R / "used.json").read_text())); yes, no = [], []
    for x in json.loads((real.R / "tuna1k.json").read_text()):
        if f"tuna|{x['video']}" in used or float(x["duration"]) > 40: continue
        c = " ".join(e["content"].lower() for g in (ast.literal_eval(x["events"]) if isinstance(x["events"], str) else x["events"]) for e in g["visual_elements"] if e["type"] == "camera")
        if re.search(r"shak|jitter|handheld|unstead", c): yes.append(x["video"])
        elif c and random.Random(x["video"]).random() < .06: no.append(x["video"])           # shake not mentioned: mostly steady
        elif re.search(r"camera (?:remains|is|stays|keeps) (?:still|fixed|static|stationary|unchanged|motionless)|doesn't (?:move|change)|does not move|fixed", c) and not re.search(r"moves|pans|zoom|follow|pull|push|close", c): no.append(x["video"])
    r = random.Random(4); print(len(yes), "shaky,", len(no), "steady in the set"); r.shuffle(yes); r.shuffle(no); L = [(v, 1) for v in yes[:36]] + [(v, 0) for v in no[:36]]
    def one(a):
        i, (v, y) = a; m = next((names[k] for k in names if k.endswith("/" + v) or k == v), None); f = D / f"{i:02d}_{y}.mp4"
        try: m and not f.exists() and real.fetch(U, I[m], m, f)
        except Exception as e: print(v, e)
    with ThreadPoolExecutor(6) as ex: list(ex.map(one, enumerate(L)))
    print(len(list(D.glob("*.mp4"))), "videos")
else:
    sys.path.insert(0, str(B.parent / "skills/video-mode/scripts")); import vx, numpy as np, cv2
    from concurrent.futures import ProcessPoolExecutor
    def one(f):
        w = D / (f.stem + ".vx"); w.mkdir(exist_ok=True); vx.probe(str(f), w); j = vx.Job(w); meta, maps, _, whole, moves, cam, _ = vx.scan(j); t = np.array([m[0] for m in meta]); fps = (len(t) - 1) / (t[-1] - t[0]); cuts = vx.find_cuts(whole, fps); return f.stem, cam, t, [int(c) for c in np.flatnonzero(cuts)], fps
    import pickle
    with ProcessPoolExecutor(2) as ex: R = list(ex.map(one, sorted(D.glob("*.mp4"))))
    (D / "cam.pkl").write_bytes(pickle.dumps(R)); print(len(R), "measured", R[0][1][:4])
