"""Score analysis folders against the answer keys. Usage: score.py <runs folder> [clip ...]"""
import difflib, json, re, sys
from pathlib import Path
B = Path(__file__).parent; C = B / "work/clips"
sq = lambda s: re.sub(r"[^a-z0-9+]", "", s.lower())
def like(a, b):
    a, b = sq(a), sq(b)
    if re.findall(r"\d+", a) != re.findall(r"\d+", b): return False
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= .85 or (len(a) >= 5 and a in b)

def views(d):
    """[(frame, zoomed box or None)]: every picture prepared for looking at."""
    v = d / "views.json"
    if v.exists(): return [(x["frame"], x.get("box")) for x in json.loads(v.read_text())]
    return [(int(p.stem[1:]), None) for p in (d / "keep").glob("*.jpg")]

def picture(name, d):
    T = json.loads((C / f"{name}.json").read_text()); fps = T["fps"]; V = views(d); tl = json.loads((d / "timeline.json").read_text())
    text = [(e["start"], e["end"], re.sub(r" \[uncertain\]| \(typed from .*", "", e["text"])) for e in tl if e["type"] == "TEXT"]; rows, used, by = [], set(), {}
    for e in T["events"]:
        seen = any(e["a"] <= n <= e["b"] for n, _ in V); r = dict(kind=e["kind"], seen=seen)
        if e.get("text"):
            a, b = e["a"] / fps, (e["b"] + 1) / fps
            hit = [(i, abs(s - a)) for i, (s, z, t) in enumerate(text) if like(e["text"], t) and z > a - .1 and s < b + .1]
            r["read"] = bool(hit); used |= {i for i, _ in hit}
            if hit: r["late"] = min(x for _, x in hit)
            r["seen"] = r["seen"] or r["read"]                # a caption that was read does not also need a picture
        rows.append(r); by.setdefault(e["kind"], []).append(r)
    known = " ".join(sq(e.get("text", "")) for e in T["events"])
    false = [t for i, (s, z, t) in enumerate(text) if i not in used and not (len(sq(t)) > 1 and sq(t) in known) and sq(t) not in ("editorforecastpy", "")]
    # partly typed lines are real text, not false readings
    lines = [sq(e["text"]) for e in T["events"] if e.get("text")]; false = [t for t in false if not any(l.startswith(sq(t)[:-1]) and sq(t)[:-1] for l in lines)]
    n = len(rows); rd = [r for r in rows if "read" in r]; late = [r["late"] for r in rd if r["read"]]
    print(f"{name:8} events seen {sum(r['seen'] for r in rows)}/{n}   text read {sum(r['read'] for r in rd)}/{len(rd)}   false text {len(false)}   start error median {1000 * sorted(late)[len(late) // 2] if late else 0:.0f} ms, worst {1000 * max(late, default=0):.0f} ms")
    for k, R in by.items():
        bad = [i for i, r in enumerate(R) if not r["seen"] or r.get("read") is False]
        if bad: print(f"           {k}: {len(bad)} of {len(R)} missed", [("unseen" if not R[i]["seen"] else "") + ("/unread" if R[i].get("read") is False else "") for i in bad])
    if false: print("           false:", false[:8])
    return dict(clip=name, events=n, seen=sum(r["seen"] for r in rows), texts=len(rd), read=sum(r["read"] for r in rd), false_text=len(false))

if __name__ == "__main__":
    R = Path(sys.argv[1]); out = [picture(c, R / f"{c}.vx") for c in sys.argv[2:] or ["flash", "screen", "game", "sync"] if (R / f"{c}.vx/timeline.json").exists()]
    print("TOTAL events seen", sum(o["seen"] for o in out), "/", sum(o["events"] for o in out), " text read", sum(o["read"] for o in out), "/", sum(o["texts"] for o in out), " false text", sum(o["false_text"] for o in out))
