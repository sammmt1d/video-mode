"""Completeness: a fresh session is only asked what happens in the video; a second one, which never sees the video, checks its answer
against a description written by the data set's authors, fact by fact.
describe.py draw <set> <seed> <n>  |  describe.py ask <set> <tag>  |  describe.py grade <set> <tag>  |  describe.py show <set> <tag>      (blind.py prep makes the analysis)"""
import json, os, random, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
B = Path(__file__).resolve().parent; R = B / "data/real"; what, st = sys.argv[1:3]; V = R / st

def session(prompt, cwd, tools=(), extra=()):
    r = subprocess.run(["claude", "-p", prompt, "--output-format", "stream-json", "--verbose", "--strict-mcp-config", "--disable-slash-commands", "--tools", "Read,Bash" if tools else "", "--disallowedTools", "Write,Edit,WebSearch,WebFetch,Agent,Task" + ("" if tools else ",Read,Bash,Glob,Grep"), *(["--allowedTools", ",".join(tools)] if tools else []), *extra, *(["--model", os.environ["MODEL"]] if os.environ.get("MODEL") else []), "--max-turns", "40"], cwd=cwd, capture_output=True, text=True, timeout=1500, stdin=subprocess.DEVNULL)
    return r.stdout, next((x for x in map(json.loads, (l for l in r.stdout.splitlines() if l.startswith("{"))) if x.get("type") == "result"), {})

if what == "draw":
    sys.argv = ["real.py"]; import real; seed, n = map(int, (os.environ["SEED"], os.environ["N"])); w = json.loads((R / "worldsense.json").read_text()); used = json.loads((R / "used.json").read_text()); r = random.Random(seed)
    U = [real.H + f"honglyhly/WorldSense/resolve/main/worldsense_videos_{i}.zip" for i in range(9)]; I = real.index("worldsense", U); names = {Path(k).stem: k for k in I}; V.mkdir(exist_ok=True); L = [k for k in sorted(w) if len(w[k].get("video_caption", "").split()) > 60 and f"worldsense|{w[k].get('video_id', k)}" not in used and w[k].get("video_id", k) in names]; r.shuffle(L); key, src = {}, {}
    for k in L:
        if len(src) == n: break
        i = w[k].get("video_id", k); v = f"v{len(src):02d}"; f = V / f"{v}.mp4"; real.fetch(U, I[names[i]], names[i], f); d = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)], capture_output=True, text=True).stdout or 0)
        if not 1 <= d <= 183: f.unlink(); continue
        src[v] = dict(source="worldsense", id=i, seconds=round(d, 1)); key[v] = w[k]["video_caption"]; used.append(f"worldsense|{i}")
    (V / "source.json").write_text(json.dumps(src)); (V / "questions.json").write_text(json.dumps({v: [] for v in src})); (R / "answers" / f"{st}.json").write_text(json.dumps(key)); (R / "used.json").write_text(json.dumps(used)); print([x["seconds"] for x in src.values()]); sys.exit()
tag = sys.argv[3]; W = B / "work/real" / st / tag; S = W / "skill"; A = W / "described"; A.mkdir(exist_ok=True, parents=True); K = json.loads((R / "answers" / f"{st}.json").read_text())

def ask(v):
    f = A / f"{v}.jsonl"
    if f.exists() and '"type":"result"' in f.read_text(): return
    while not (W / f"{v}.log").exists(): time.sleep(3)
    out, res = session(f"Video mode on. Read {S}/SKILL.md and follow it. The video is {V}/{v}.mp4; its analysis folder {W}/{v}.vx has already been made with `vx run` (vx is `bash {S}/scripts/vx`), so go straight to looking.\n\nWhat happens in this video?", W, [f"Read", f"Bash(bash {S}/scripts/vx:*)", "Bash(bash skill/scripts/vx:*)", "Bash(cd:*)", "Bash(ls:*)", "Bash(cat:*)"], ["--add-dir", str(W)])
    if not res or res.get("is_error"): return print(v, "NOT ANSWERED:", str(res.get("result"))[:100], flush=True)
    f.write_text(out); print(v, res.get("duration_ms"), res.get("total_cost_usd"), flush=True)
def said(v): return next(x for x in map(json.loads, (l for l in (A / f"{v}.jsonl").read_text().splitlines() if l.startswith("{"))) if x.get("type") == "result")["result"]
def grade(v):
    f = A / f"{v}.grade.json"
    if f.exists() or not (A / f"{v}.jsonl").exists(): return
    old = W.parent / os.environ.get("FACTS", "-") / "described" / f"{v}.grade.json"; ref = K[v]       # same facts as an earlier version, so that the two can be compared
    if old.exists(): ref = "(already broken into facts; keep exactly these, in this order)\n" + "\n".join("- " + x["fact"] for x in json.loads(old.read_text()))
    if isinstance(K[v], list):                           # facts written by people: keep them exactly
        out, res = session("REPORT describes a video. For each numbered FACT (written by a careful human annotator of the same video), say whether REPORT covers it (same thing, any wording, also if it follows directly from what REPORT says), misses it, or contradicts it.\n\nFACTS:\n" + "\n".join(f"{i}. {x['fact']}" for i, x in enumerate(K[v])) + "\n\nREPORT:\n" + said(v) + '\n\nAnswer with JSON only, one entry per fact in the same order: [{"i": 0, "verdict": "covered|missing|contradicted", "note": "only if contradicted: what REPORT says instead"}, ...]', "/tmp")
        if not res or res.get("is_error"): return print(v, "NOT GRADED:", str(res.get("result"))[:100], flush=True)
        t = res["result"]; G = json.loads(t[t.index("["):t.rindex("]") + 1]); assert len(G) == len(K[v]), (v, len(G), len(K[v])); f.write_text(json.dumps(G)); return print(v, "graded", round(res.get("total_cost_usd", 0), 2), flush=True)
    out, res = session("Two people described the same video. Break REFERENCE into its separate checkable facts about what is seen, heard, said or done (skip opinions, mood and interpretation). First, from REFERENCE alone, mark each fact main (someone retelling the video would need it: events, actions, people, places, key objects, words that matter) or not (incidental colours, positions, background items, camera remarks). Then say whether REPORT covers it (same fact, any wording), misses it, or contradicts it.\n\nREFERENCE:\n" + ref + "\n\nREPORT:\n" + said(v) + '\n\nAnswer with JSON only: [{"fact": "...", "main": true, "verdict": "covered|missing|contradicted", "note": "what the report says instead, if contradicted"}, ...]', "/tmp")
    if not res or res.get("is_error"): return print(v, "NOT GRADED:", str(res.get("result"))[:100], flush=True)
    t = res.get("result", ""); f.write_text(json.dumps(json.loads(t[t.index("["):t.rindex("]") + 1]), indent=1)); print(v, "graded", flush=True)
if what in ("ask", "grade"):
    with ThreadPoolExecutor(3) as ex: list(ex.map(ask if what == "ask" else grade, sys.argv[4:] or sorted(K)))
if what == "show":
    n = dict(covered=0, missing=0, contradicted=0)
    for v in sys.argv[4:] or sorted(K):
        if not (A / f"{v}.grade.json").exists(): continue
        for x in json.loads((A / f"{v}.grade.json").read_text()):
            x["verdict"] = {"missed": "missing"}.get(x["verdict"], x["verdict"]); n[x["verdict"]] = n.get(x["verdict"], 0) + 1
            if x["verdict"] != "covered": print(v, x["verdict"].upper(), "-", x["fact"], "|", x.get("note", ""))
    print(n); G = [x for v in sys.argv[4:] or sorted(K) if (A / f"{v}.grade.json").exists() for x in json.loads((A / f"{v}.grade.json").read_text())]
    for name, L in (("main", [x for x in G if x.get("main")]), ("detail", [x for x in G if x.get("main") is False])): print(name, sum(x["verdict"] == "covered" for x in L), "of", len(L), "covered,", sum(x["verdict"] == "contradicted" for x in L), "contradicted")
