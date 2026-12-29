"""Did a test session touch anything beyond its own video, its analysis folder and the skill?   audit.py [set/tag ...]"""
import json, re, sys
from pathlib import Path
B = Path(__file__).resolve().parent / "work/real"; runs = [B / a for a in sys.argv[1:]] or sorted({p.parent for p in B.glob("*/*/answers")} | {p.parent for p in B.glob("*/*/described")})
for W in runs:
    n = bad = 0
    for f in sorted([*W.glob("answers/*.jsonl"), *W.glob("described/*.jsonl")]):
        v = f.stem; n += 1; L = [json.loads(l) for l in f.read_text().splitlines() if l.startswith("{")]; res = {}
        for x in L:
            if x.get("type") == "user":
                for c in x["message"]["content"]:
                    if isinstance(c, dict) and c.get("type") == "tool_result": res[c["tool_use_id"]] = str(c.get("content"))
        for x in L:
            if x.get("type") != "assistant": continue
            for c in x["message"]["content"]:
                if c.get("type") != "tool_use": continue
                t = json.dumps(c["input"]); out = res.get(c["id"], ""); why = []
                if re.search(r"answers|official|truth|questions\.json|source\.json|data/real(?!/[a-z0-9]+/" + v + r"\b)", t): why.append("asked for it")
                if re.search(r"answers/|\.grade|sealed\d?\.json|questions\.json", out): why.append("shown in the reply")
                if re.search(r"\bv(\d\d)\.(?:vx|mp4|jsonl)", t) and any(m != v[1:] for m in re.findall(r"\bv(\d\d)\.(?:vx|mp4|jsonl)", t)): why.append("another video")
                if why: bad += 1; print(f"{W.parent.name}/{W.name} {v}: {', '.join(why)} | {c['name']} {t[:230]} | reply: {out[:260]!r}")
    print(f"== {W.parent.name}/{W.name}: {n} sessions, {bad} calls to look at")
