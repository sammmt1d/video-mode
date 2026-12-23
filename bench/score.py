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
            if hit: r["late"] = min(x for _, x in hit); r["off"] = min(abs(text[i][1] - b) for i, _ in hit); r["what"] = e["text"]
            r["seen"] = r["seen"] or r["read"]                # a caption that was read does not also need a picture
        rows.append(r); by.setdefault(e["kind"], []).append(r)
    film = [(a / fps - .1, b / fps + .1) for a, b in T.get("film", [])]                       # real footage has writing of its own, which is not in the answer key
    known = " ".join(sq(e.get("text", "")) for e in T["events"])
    false = [t for i, (s, z, t) in enumerate(text) if i not in used and not any(p <= s <= q or p <= z <= q for p, q in film) and not (len(sq(t)) > 1 and sq(t) in known) and sq(t) not in ("editorforecastpy", "")]
    # partly typed lines are real text, not false readings
    lines = [sq(e["text"]) for e in T["events"] if e.get("text")]; false = [t for t in false if not any(l.startswith(sq(t)[:-1]) and sq(t)[:-1] for l in lines)]
    n = len(rows); rd = [r for r in rows if "read" in r]; late = [r["late"] for r in rd if r["read"]]; off = sorted((r["off"], r["what"]) for r in rd if r["read"])
    print(f"{name:8} events seen {sum(r['seen'] for r in rows)}/{n}   text read {sum(r['read'] for r in rd)}/{len(rd)}   false text {len(false)}   start error median {1000 * sorted(late)[len(late) // 2] if late else 0:.0f} ms, worst {1000 * max(late, default=0):.0f} ms")
    if off: print(f"           end error median {1000 * off[len(off) // 2][0]:.0f} ms, over 0.3 s: {sum(o > .3 for o, _ in off)} of {len(off)}", [(round(o, 1), w) for o, w in off if o > .3][-6:])
    if "cuts" in T:
        got = {round(e["start"] * fps) for e in tl if e["type"] == "CUT"}; want = set(T["cuts"]); own = {c for c in got if any(a + .2 < c / fps < b - .2 for a, b in film)}
        cm = [c for c in want if not any(abs(c - g) <= 1 for g in got)]; print(f"           cuts found {len(want) - len(cm)}/{len(want)}, extra {len([g for g in got - own if not any(abs(c - g) <= 1 for c in want)])}")
    for k, R in by.items():
        bad = [i for i, r in enumerate(R) if not r["seen"] or r.get("read") is False]
        if bad: print(f"           {k}: {len(bad)} of {len(R)} missed", [("unseen" if not R[i]["seen"] else "") + ("/unread" if R[i].get("read") is False else "") for i in bad])
    if false: print("           false:", false[:8])
    return dict(clip=name, events=n, seen=sum(r["seen"] for r in rows), texts=len(rd), read=sum(r["read"] for r in rd), false_text=len(false))

def camera(name, d):
    """Was each known camera move reported in the right direction, and nothing in the still shots?"""
    T = json.loads((C / f"{name}.json").read_text()); L = json.loads((d / "frames.json").read_text())["camera"]; ok, bad = 0, []
    say = dict(right="right", left="left", up="up", down="down", clockwise="clockwise", anticlockwise="anticlockwise"); say.update({"in": "in", "out": "out"})
    for m in T["moves"]:
        got = " ".join(w for a, b, w in L if min(b, m["end"]) - max(a, m["start"]) > .5); words = set(re.findall(r"[a-z]+", re.sub(r"\(.*?\)", "", got))) & set(say.values())
        if words == (set() if m["move"] == "still" else {say[m["move"]]}): ok += 1
        else: bad.append((m["start"], m["move"], got))
    print(f"{name:20} camera moves right {ok}/{len(T['moves'])}", bad); return ok

def sounds(name, d):
    """Was each everyday sound named (or a close synonym), and when did it start?"""
    from soundmap import OK, PAR
    T = json.loads((C / f"{name}.json").read_text()); A = json.loads((d / "audio.json").read_text())[0]; hit, late, miss = 0, [], []
    for e in T["sounds"]:
        g = [s for s in A["sounds"] if s["label"] in OK[e["label"]] and s["start"] < e["end"] + .3 and s["end"] > e["start"] - .3]
        if g: hit += 1; late.append(min(abs(s["start"] - e["start"]) for s in g))
        else: miss.append(e["label"])
    wrong = [s["label"] for s in A["sounds"] if s["label"] not in PAR and "peech" not in s["label"] and not any(s["label"] in OK[e["label"]] and s["start"] < e["end"] + 1 and s["end"] > e["start"] - 1 for e in T["sounds"])]
    print(f"{name:20} sounds named {hit}/{len(T['sounds'])}  wrong labels {len(wrong)}  start error median {sorted(late)[len(late) // 2] if late else 0:.2f}s  missed {miss}  wrong {wrong[:8]}")
    return dict(clip=name, sounds=len(T["sounds"]), named=hit, wrong=len(wrong))

def speech(name, d):
    from speech_score import score
    T = json.loads((C / f"{name}.json").read_text())["speech"]; A = json.loads((d / "audio.json").read_text())[0]; W = [(w[0], w[1], w[2], L["speaker"], L["start"]) for L in A["speech"] if not L.get("background") for w in L["words"]]
    s = score(T, [w[:4] for w in W]); d_ = [x for L in A["speech"] for x in L["doubtful"]]
    # who said it: share of words, not in overlaps, whose label maps to the right person under the best one-to-one matching
    from scipy.optimize import linear_sum_assignment; import numpy as np
    R = []
    for w in W:
        m = (w[1] + w[2]) / 2; r = [t for t in T if t["start"] - .1 <= m <= t["end"] + .1]
        if len(r) == 1 and r[0].get("speaker"): R.append((str(r[0]["speaker"]), w[3] or "-"))
    who = ""
    if R:
        a, b = sorted({x for x, _ in R}), sorted({y for _, y in R}); M = np.zeros((len(a), len(b)))
        for x, y in R: M[a.index(x), b.index(y)] += 1
        i, j = linear_sum_assignment(-M); who = f"  right speaker {100 * M[i, j].sum() / len(R):.0f}% ({len(b)} found, {len(a)} real)"
    ex = {}
    for q in s["extra"]: ex[q] = ex.get(q, 0) + 1
    from speech_score import toks
    wrong_flagged = sum(any(ex.get(z) for z in toks(x)) for x in d_)
    on = [min((abs(L["start"] - t["start"]) for t in T), default=9) for L in A["speech"]]
    print(f"{name:20} missed {s['missed_pct']:4.1f}%  false {s['false_pct']:4.1f}%  of {s['words']} words{who}  flagged unsure {len(d_)} (of which wrong {wrong_flagged})  {A.get('timing')}")
    if "-v" in sys.argv: print("     lost:", " ".join(s["lost"])[:300], "\n     extra:", " ".join(s["extra"])[:300])
    return dict(clip=name, **{k: s[k] for k in ("words", "missed", "false", "missed_pct", "false_pct")})

if __name__ == "__main__":
    if "--sounds" in sys.argv:
        R = Path(sys.argv[1]); O = [sounds(c, R / f"{c}.vx") for c in sys.argv[2:] if c[0] != "-" and (R / f"{c}.vx/audio.json").exists()]
        print("TOTAL sounds named", sum(o["named"] for o in O), "/", sum(o["sounds"] for o in O), " wrong labels", sum(o["wrong"] for o in O)); sys.exit()
    if "--camera" in sys.argv: camera(sys.argv[2], Path(sys.argv[1]) / f"{sys.argv[2]}.vx"); sys.exit()
    if "--speech" in sys.argv:
        R = Path(sys.argv[1]); O = [speech(c, R / f"{c}.vx") for c in sys.argv[2:] if c[0] != "-" and (R / f"{c}.vx/audio.json").exists()]
        n = sum(o["words"] for o in O); print(f"TOTAL missed {100 * sum(o['missed'] for o in O) / n:.1f}%  false {100 * sum(o['false'] for o in O) / n:.1f}%  of {n} words"); sys.exit()
    R = Path(sys.argv[1]); out = [picture(c, R / f"{c}.vx") for c in sys.argv[2:] or ["flash", "screen", "game", "sync"] if (R / f"{c}.vx/timeline.json").exists()]
    print("TOTAL events seen", sum(o["seen"] for o in out), "/", sum(o["events"] for o in out), " text read", sum(o["read"] for o in out), "/", sum(o["texts"] for o in out), " false text", sum(o["false_text"] for o in out))
