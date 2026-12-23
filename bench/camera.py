"""Camera lines for finished runs, measured again with the code as it is now:  camera.py run.vx [run.vx ...]"""
import sys, contextlib, io, os; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills/video-mode/scripts")); import vx, numpy as np
for d in sys.argv[1:]:
    job = vx.Job(d); meta, _, _, whole, _, cam = vx.scan(job); times = np.array([m[0] for m in meta]); fps = (len(meta) - 1) / max(1e-6, times[-1] - times[0])
    print(d, *(f"   {a:.2f}-{b:.2f} {w}" for a, b, w in vx.camera_moves(cam, times, vx.find_cuts(whole, fps), whole)), sep="\n", flush=True)
