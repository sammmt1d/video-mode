"""Download the benchmark's source audio. Every item comes with a transcript or label written by the dataset's authors."""
import json, re, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

D = Path(__file__).parent / "data"; D.mkdir(exist_ok=True)
API = "https://datasets-server.huggingface.co/rows?"

def get(url, path=None, tries=5):
    for i in range(tries):
        try:
            b = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "bench"}), timeout=60).read()
            if path: Path(path).write_bytes(b)
            return b
        except Exception as e:
            if i == tries - 1: raise
            time.sleep(2 * (i + 1))

def rows(ds, cfg, split, off, n):
    return json.loads(get(API + urllib.parse.urlencode(dict(dataset=ds, config=cfg, split=split, offset=off, length=n))))["rows"]

def main():
    man = {}
    # English read speech, ten speakers (LibriSpeech test-clean, CC BY 4.0)
    out = []
    for off in range(20, 2600, 260):
        for r in rows("openslr/librispeech_asr", "clean", "test", off, 3):
            r = r["row"]; p = D / f"libri_{r['id']}.audio"
            if not p.exists(): get(r["audio"][0]["src"], p)
            out.append(dict(file=p.name, text=r["text"], speaker=r["speaker_id"]))
    man["libri"] = out; print("libri", len(out), "speakers", len({o["speaker"] for o in out}), flush=True)
    # Accented English on everyday microphones (Common Voice 17, CC0)
    acc = ["United States English", "England English", "Scottish English", "Irish English", "Australian English", "Canadian English", "New Zealand English", "Filipino", "German English,Non native speaker",
           "India and South Asia (India, Pakistan, Sri Lanka)", "Southern African (South Africa, Zimbabwe, Namibia)", "Singaporean English", "Hong Kong English", "West Indies and Bermuda (Bahamas, Bermuda, Jamaica, Trinidad)"]
    def accent(a):
        L = []; q = urllib.parse.urlencode(dict(dataset="fixie-ai/common_voice_17_0", config="en", split="test", where=f"\"accent\"='{a}'", offset=0, length=6))
        try: got = json.loads(get("https://datasets-server.huggingface.co/filter?" + q))["rows"]
        except Exception as e: print("skipped", a, e, flush=True); return a, L
        for r in got:
            r = r["row"]; p = D / f"cv_{re.sub('[^A-Za-z]+', '-', a)[:18]}_{len(L)}.audio"
            if not p.exists(): get(r["audio"][0]["src"], p)
            L.append(dict(file=p.name, text=r["sentence"], accent=a))
        return a, L
    with ThreadPoolExecutor(4) as ex: man["accents"] = {a: L for a, L in ex.map(accent, acc) if L}
    print("accents", {a[:12]: len(L) for a, L in man["accents"].items()}, flush=True)
    # Real meeting talk with true timing, so overlaps are genuine (AMI, headset microphones, CC BY 4.0)
    man["ami"] = {}
    for name, m, t0 in (("dev", "EN2002a", 600), ("held", "ES2004b", 900)):
        q = urllib.parse.urlencode(dict(dataset="edinburghcstr/ami", config="ihm", split="test", where=f"\"meeting_id\"='{m}' AND \"begin_time\">={t0} AND \"begin_time\"<{t0 + 110}", offset=0, length=100))
        got = json.loads(get("https://datasets-server.huggingface.co/filter?" + q))["rows"]
        def seg(r):
            r = r["row"]; p = D / f"ami_{r['audio_id']}.audio"
            if not p.exists(): get(r["audio"][0]["src"], p)
            return dict(file=p.name, text=r["text"], speaker=r["speaker_id"], start=r["begin_time"], end=r["end_time"], meeting=r["meeting_id"])
        with ThreadPoolExecutor(6) as ex: man["ami"][name] = list(ex.map(seg, got))
        print("ami", name, len(got), {x["meeting"] for x in man["ami"][name]}, flush=True)
    # Everyday sounds (ESC-50, CC BY-NC 3.0)
    raw = "https://raw.githubusercontent.com/karolpiczak/ESC-50/master/"
    want = "dog rooster crying_baby clapping door_wood_knock siren car_horn glass_breaking thunderstorm laughing engine helicopter cat keyboard_typing clock_alarm church_bells footsteps coughing rain vacuum_cleaner".split()
    meta = [l.split(",") for l in get(raw + "meta/esc50.csv").decode().splitlines()[1:]]; S = []
    for w in want:
        for m in [m for m in meta if m[3] == w][:4]:
            p = D / f"esc_{w}_{m[0]}"
            if not p.exists(): get(raw + "audio/" + m[0], p)
            S.append(dict(file=p.name, label=w))
    man["esc"] = S; print("esc", len(S))
    (D / "manifest.json").write_text(json.dumps(man, indent=1, ensure_ascii=False))

def real():
    """Real footage: a public-domain film for the mixed clips, and randomly drawn MotionBench questions (seed, count) whose official
    answers are kept in a separate file so that they can be answered blind."""
    import random, subprocess
    f = D / "film/duck.mp4"; f.parent.mkdir(exist_ok=True)
    if not f.exists(): subprocess.run(["curl", "-sfL", "-o", str(f), "https://archive.org/download/gov.ntis.ava11109vnb1/" + "ava11109vnb1.mp4"], check=True)
    base = "https://huggingface.co/datasets/zai-org/MotionBench/resolve/main/MotionBench/"; m = D / "mb"; m.mkdir(exist_ok=True)
    if not (m / "meta.jsonl").exists(): get(base + "video_info.meta.jsonl", m / "meta.jsonl")
    seed, n = int(sys.argv[2]), int(sys.argv[3]); L = [json.loads(l) for l in open(m / "meta.jsonl")]; r = random.Random(seed); o = m / f"seed{seed}"; o.mkdir(exist_ok=True)
    pool = [(l["question_type"], l["video_path"], q["question"], q["answer"]) for l in L for q in l["qa"] if q.get("answer") != "NA"]; ask, key = {}, {}
    kinds = [k for k in sorted({p[0] for p in pool}) if len(sys.argv) < 5 or any(w in k.lower() for w in sys.argv[4].split(","))]; picks = [r.choice([p for p in pool if p[0] == kinds[i % len(kinds)]]) for i in range(n)]
    for i, (k, p, q, a) in enumerate(picks):
        for d in ("public-dataset/", "self-collected/"):
            if subprocess.run(["curl", "-sfL", "-m", "90", "-o", str(o / f"q{i:02d}.mp4"), base + d + p]).returncode == 0: ask[f"q{i:02d}"], key[f"q{i:02d}"] = dict(kind=k, question=q), a; break
    (o / "questions.json").write_text(json.dumps(ask, indent=1)); (o / "official.json").write_text(json.dumps(key)); print(len(ask), "questions in", o, sorted(kinds))

real() if sys.argv[1:2] == ["real"] else main()          # fetch.py            speech and sounds
                                                         # fetch.py real 7 10   film, and 10 MotionBench questions drawn with seed 7; a 4th word such as order,count keeps to those kinds
