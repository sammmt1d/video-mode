"""Lay out the sheets of finished runs again with the code as it is now, in copies:  sheetsonly.py <out folder> run.vx [run.vx ...]"""
import shutil, sys; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills/video-mode/scripts")); import vx
o = Path(sys.argv[1]); o.mkdir(parents=True, exist_ok=True)
for d in map(Path, sys.argv[2:]):
    t = o / d.name; shutil.rmtree(t, ignore_errors=True); shutil.copytree(d, t, ignore=shutil.ignore_patterns("zoom", "sheets")); vx.stage_sheets(vx.Job(str(t)), None)
