"""Re-run only the text reading on finished runs (frames are reused), to compare settings.  textonly.py <looks> <out> run.vx ..."""
import sys, time, shutil, json, subprocess; from pathlib import Path; B = Path(__file__).resolve().parent; sys.path.insert(0, str(B.parent / "skills/video-mode/scripts")); import vx
if __name__ == "__main__":
    vx.TEXT_LOOKS = float(sys.argv[1]) if "." in sys.argv[1] else int(sys.argv[1]); out = Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True); vx.log = lambda m: print("   ", m.strip())
    for d in sys.argv[3:]:
        d = Path(d); n = out / d.name; shutil.rmtree(n, ignore_errors=True); subprocess.run(["cp", "-al", d, n], check=True)
        for f in n.glob("*.*"):
            if f.is_file(): q = f.read_bytes(); f.unlink(); f.write_bytes(q)              # own copies of everything that gets rewritten
        for f in ("text.json", "conflicts.json"): (n / f).unlink(missing_ok=True)
        for T in (A := vx.jload(n / "audio.json") or []): T["unnamed_sounds"] = [[*u, []][:3] for u in T.get("unnamed_sounds", [])]
        vx.jsave(n / "audio.json", A); t = time.time(); job = vx.Job(str(n)); vx.stage_text(job, None); vx.build(job); print(d.name, f"{time.time() - t:.0f}s", flush=True)
