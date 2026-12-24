"""Repetition clips with official counts (MotionBench), for testing motion measurements without any Claude session.
counts.py fetch <seed> <n>   into data/counts/, never a clip used by another set"""
import json, random, re, subprocess, sys; from concurrent.futures import ThreadPoolExecutor; from pathlib import Path
B = Path(__file__).resolve().parent; D = B / "data/counts"; H = "https://huggingface.co/datasets/zai-org/MotionBench/resolve/main/MotionBench/"
def pool():
    out = []
    for x in map(json.loads, open(B / "data/mb/meta.jsonl")):
        if x["question_type"] == "Repetition Count":
            for q in x["qa"]:
                m = re.search(rf"^{q['answer'][0]}[.)]\s*(\d+)\s*$", q["question"], re.M)
                if m: out.append((x["video_path"], int(m[1]), sorted(int(z) for z in re.findall(r"^[A-D][.)]\s*(\d+)\s*$", q["question"], re.M))))
    return out
def fetch(seed, n):
    D.mkdir(exist_ok=True); used = {u.split("|", 1)[1] for u in json.loads((B / "data/real/used.json").read_text())}; P = sorted(p for p in pool() if p[0] not in used); random.Random(seed).shuffle(P); f = D / "truth.json"; T = json.loads(f.read_text()) if f.exists() else {}
    def one(p):
        o = D / Path(p[0]).name
        if not o.exists() and not any(subprocess.run(["curl", "-sfL", "-m", "60", "-o", str(o), H + d + p[0]]).returncode == 0 for d in ("public-dataset/", "self-collected/")): return None
        return o.name, dict(count=p[1], choices=p[2])
    with ThreadPoolExecutor(6) as ex: T.update(dict(x for x in ex.map(one, P[:n]) if x))
    f.write_text(json.dumps(T)); print(len(T), "clips")
if __name__ == "__main__": fetch(int(sys.argv[2]), int(sys.argv[3]))
