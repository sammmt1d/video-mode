"""First-attempt test of the whole thing: a fresh Claude session per video, which gets the skill, the video and the questions, nothing else.
blind.py prep <set> <tag>            freeze the skill as it is now under this tag and analyse every video of the set
blind.py ask <set> <tag> [vNN ...]   ask (videos that already have an answer are skipped: the first attempt counts)
FROM=<older tag> blind.py prep ...   reuse that version's speech and text readings
blind.py score <set> <tag> [-v]      compare with the official answers"""
import json, os, re, shutil, subprocess, sys, time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
B = Path(__file__).resolve().parent; what, st, tag = sys.argv[1:4]; V = B / "data/real" / st; W = B / "work/real" / st / tag; S = W / "skill"; A = W / "answers"
Q = json.loads((V / "questions.json").read_text()); vids = [v for v in sys.argv[4:] if v[0] == "v"] or sorted(Q); PAR = int(os.environ.get("PAR", 3))

def prep():
    if not S.exists(): shutil.copytree(B.parent / "skills/video-mode", S)
    (W / "times.json").exists() or (W / "times.json").write_text("{}")
    def one(v):
        d = W / f"{v}.vx"
        if (W / f"{v}.log").exists(): return
        shutil.rmtree(d, ignore_errors=True)                            # half made when the machine stopped
        if (old := os.environ.get("FROM")):                             # only the pictures changed since that version: keep its speech and text readings
            o = W.parent / old / f"{v}.vx"
            while not (W.parent / old / f"{v}.log").exists(): time.sleep(3)
            shutil.copytree(o, d, ignore=shutil.ignore_patterns("zoom", "sheets", "review.json")); ver = int(re.search(r"^VERSION = (\d+)", (S / "scripts/vx.py").read_text(), re.M)[1]); (d / "state.json").write_text(json.dumps(dict(embedded=ver, text=ver, audio=ver)))
        t = time.time(); r = subprocess.run(["bash", str(S / "scripts/vx"), "run", str(V / f"{v}.mp4"), "-o", str(d)], capture_output=True, text=True); dt = time.time() - t
        (W / f"{v}.log").write_text(r.stdout + r.stderr); print(v, f"{dt:.0f}s", "FAILED " + (r.stdout + r.stderr)[-300:] if r.returncode else "", flush=True)
        T = json.loads((W / "times.json").read_text()); T[v] = round(dt, 1); (W / "times.json").write_text(json.dumps(T))
    for v in vids: one(v)

def ask():
    A.mkdir(exist_ok=True); stop = []
    def one(v):
        if stop: return
        f = A / f"{v}.jsonl"
        if f.exists() and '"type":"result"' in f.read_text(): return
        while not (W / f"{v}.log").exists(): time.sleep(3)              # still being analysed
        qs = "\n\n".join(f"Question {i + 1}: {q['question']}\n" + "\n".join(f"{'ABCDEFGH'[j]}. {c}" for j, c in enumerate(q["choices"])) for i, q in enumerate(Q[v]))
        p = (f"Video mode on. Read {S}/SKILL.md and follow it. The video is {V}/{v}.mp4; its analysis folder {W}/{v}.vx has already been made with `vx run` (vx is `bash {S}/scripts/vx`), so go straight to looking.\n\n{qs}\n\n"
             "Every question has exactly one best option. Work as you would for someone who will not ask twice. When done, give for each question one or two sentences of evidence with times, then end with one line of JSON and nothing after it, "
             'for example {"1": ["B", 90], "2": ["D", 55]}: the letter and how sure you are in percent.')
        t = time.time(); r = subprocess.run(["claude", "-p", p, "--output-format", "stream-json", "--verbose", "--strict-mcp-config", "--disallowedTools", "Write,Edit,WebSearch,WebFetch,Agent,Task", "--allowedTools", f"Read,Bash(bash {S}/scripts/vx:*),Bash(bash skill/scripts/vx:*),Bash(cd:*),Bash(ls:*),Bash(cat:*)", "--add-dir", str(W), "--max-turns", "40", *(["--model", os.environ["MODEL"]] if os.environ.get("MODEL") else [])], cwd=W, capture_output=True, text=True, timeout=1500, stdin=subprocess.DEVNULL)
        res = next((x for x in map(json.loads, (l for l in r.stdout.splitlines() if l.startswith("{"))) if x.get("type") == "result"), {})
        if not res or res.get("is_error"): stop.append(1); return print(v, "NOT ANSWERED, nothing recorded:", str(res.get("result"))[:100], flush=True)       # e.g. a usage limit: no attempt was made
        f.write_text(r.stdout); print(v, f"{time.time() - t:.0f}s", (r.stderr or "")[-200:], flush=True)
    with ThreadPoolExecutor(PAR) as ex: list(ex.map(one, vids))

def read(v):
    L = [json.loads(l) for l in (A / f"{v}.jsonl").read_text().splitlines() if l.startswith("{")]; res = next((x for x in L if x.get("type") == "result"), {}); text = res.get("result", "") or ""
    J = re.findall(r"\{[^{}]*\}", text); ans = json.loads(J[-1]) if J else {}; calls = [c for x in L if x.get("type") == "assistant" for c in x["message"]["content"] if c.get("type") == "tool_use"]
    return ans, text, calls, res

def score():
    K = json.loads((B / "data/real/answers" / f"{st}.json").read_text()); src = json.loads((V / "source.json").read_text()); by, sure, tot, ok, use = defaultdict(lambda: [0, 0]), defaultdict(lambda: [0, 0]), 0, 0, defaultdict(float); miss = []
    for v in vids:
        if not (A / f"{v}.jsonl").exists(): continue
        ans, text, calls, res = read(v); c = json.dumps(calls); peek = "answers/" in c or "official" in c
        if peek: print("!! looked for answers:", v)
        for i, (q, k) in enumerate(zip(Q[v], K[v])):
            a, p = (ans.get(str(i + 1)) or ["-", 0]); good = a == k; tot += 1; ok += good
            for key in (src[v]["source"], "kind " + q["kind"][:30], "length " + ("under 15 s" if src[v]["seconds"] < 15 else "15-60 s" if src[v]["seconds"] <= 60.5 else "1-3 min")): by[key][0] += good; by[key][1] += 1
            b = "sure 90+" if p >= 90 else "sure 70-89" if p >= 70 else "sure under 70"; sure[b][0] += good; sure[b][1] += 1
            if not good: miss.append((v, i + 1, src[v]["source"], q["kind"], q["question"], q["choices"], a, p, k))
        use["cost"] += res.get("total_cost_usd", 0); use["turns"] += res.get("num_turns", 0); use["seconds"] += res.get("duration_ms", 0) / 1000; use["pictures"] += sum(c["name"] == "Read" and c["input"].get("file_path", "").endswith(("jpg", "png")) for c in calls); use["strips"] += sum(c["name"] == "Bash" and (" strip " in c["input"].get("command", "") or " frame " in c["input"].get("command", "")) for c in calls); use["n"] += 1
    M = defaultdict(int); [M.__setitem__(m, M[m] + 1) for v in vids if (A / f"{v}.jsonl").exists() for m in read(v)[3].get("modelUsage", {})]; print("answered by", dict(M), "" if len(M) < 2 else "   !! more than one model: do not mix or compare")
    print(f"{ok} of {tot} right ({100 * ok / max(tot, 1):.0f}%)"); [print(f"   {k:44} {a}/{b}") for k, (a, b) in sorted(by.items())]; [print(f"   {k:44} {a}/{b}") for k, (a, b) in sorted(sure.items())]
    n = max(1, use["n"]); print("   per video:", {k: round(x / n, 2) for k, x in use.items() if k != "n"})
    if "-v" in sys.argv: [print(f"\n{v} question {i} [{s}, {kind}] {q}\n   {c}\n   said {a} ({p}%), official {k}") for v, i, s, kind, q, c, a, p, k in miss]
{"prep": prep, "ask": ask, "score": score}[what]()
