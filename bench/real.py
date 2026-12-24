"""Real videos with questions whose official answers were written by other people.
real.py <set name> <seed> <scale> ['{"source:kind words": number, ...}']     draws videos from six public question sets (scale 1 = 26 videos), fetches only those, and writes
data/real/<set>/vNN.<ext>, data/real/<set>/questions.json and, apart from them, data/real/answers/<set>.json
Videos used by an earlier set are never drawn again (data/real/used.json). Needs pyarrow."""
import ast, bisect, io, json, os, random, re, subprocess, sys, tarfile, time, urllib.request, zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pyarrow.parquet as pq
R = Path(__file__).resolve().parent / "data/real"; H = "https://huggingface.co/datasets/"

class Remote(io.RawIOBase):
    """A file on the web, read in pieces."""
    def __init__(self, url):
        self.url, self.at, self.block = url, 0, {}; r = self.open("bytes=0-0"); self.size = int(r.headers["Content-Range"].split("/")[1]); r.read()
    def open(self, rng):
        for k in range(6):
            try: return urllib.request.urlopen(urllib.request.Request(self.url, headers={"Range": rng, "User-Agent": "python"}), timeout=60)
            except Exception:
                if k == 5: raise
                time.sleep(2 ** k)
    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.at
    def seek(self, o, w=0): self.at = (0, self.at, self.size)[w] + o; return self.at
    def read(self, n=-1):
        n = self.size - self.at if n is None or n < 0 else min(n, self.size - self.at)
        if n <= 0: return b""
        B = 1 << 16
        if n >= B: d = self.open(f"bytes={self.at}-{self.at + n - 1}").read(); self.at += len(d); return d
        k = self.at // B
        if k not in self.block: self.block[k] = self.open(f"bytes={k * B}-{min(self.size, k * B + 2 * B) - 1}").read()
        o = self.at - k * B; d = self.block[k][o:o + n]; self.at += len(d); return d

def whole(url):
    """tar files have no table of contents, so they are fetched once."""
    f = R / url.rsplit("/", 1)[1]
    if not f.exists(): t = f.with_suffix(".part"); subprocess.run(["curl", "-sfL", "--retry", "5", "-C", "-", "-o", str(t), url], check=True); t.rename(f)
    return f

def index(name, urls):
    """{file name: (url number, place)} of every video in remote zip or tar files, kept on disk."""
    f = R / f"index_{name}.json"
    if f.exists(): return json.loads(f.read_text())
    out = {}
    for i, u in enumerate(urls):
        if u.endswith(".tar"):
            with tarfile.open(whole(u)) as t: out.update({m.name: (i, m.offset_data, m.size) for m in t if m.isreg()})
        else:
            for z in zipfile.ZipFile(Remote(u)).infolist():
                if not z.is_dir(): out[z.filename] = (i, z.header_offset, z.file_size)
        print("indexed", u.rsplit("/", 1)[1], len(out), flush=True)
    f.write_text(json.dumps(out)); return out

def fetch(urls, place, name, to):
    i, at, size = place
    if urls[i].endswith(".tar"):
        with open(whole(urls[i]), "rb") as f: f.seek(at); to.write_bytes(f.read(size))
    else:
        with zipfile.ZipFile(Remote(urls[i])) as z: to.write_bytes(z.read(name))

def got(name, url):
    f = R / name
    if not f.exists(): urllib.request.urlretrieve(url, f)
    return f

def opts(xs): return [re.sub(r"^\(?[A-Z][.)]\s*", "", str(x)).strip() for x in xs]

def pool():
    """[(source, video key, archive urls or direct url list, kind, question, choices, answer letter)]"""
    L = []
    for x in json.loads(got("dailyomni.json", H + "liarliar/Daily-Omni/resolve/main/qa.json").read_text()): L.append(("dailyomni", x["video_id"], x["Type"], x["Question"], opts(x["Choice"]), x["Answer"].strip()[0]))
    for x in pq.read_table(got("videomme.parquet", H + "lmms-lab/Video-MME/resolve/main/videomme/test-00000-of-00001.parquet")).to_pylist():
        if x["duration"] == "short" and x["domain"] != "Multilingual": L.append(("videomme", x["videoID"], x["task_type"], x["question"], opts(ast.literal_eval(x["options"]) if isinstance(x["options"], str) else x["options"]), x["answer"].strip()[0]))
    for x in pq.read_table(got("perception.parquet", H + "lmms-lab/PerceptionTest_Val/resolve/main/mc_question_val/validation-00000-of-00001.parquet")).to_pylist():
        o = ast.literal_eval(x["options"]) if isinstance(x["options"], str) else x["options"]; L.append(("perception", x["video_name"], f"{x['tag']}", x["question"], opts(o), "ABCDE"[int(x["answer_id"])]))
    for x in pq.read_table(got("tempcompass_mc.parquet", H + "lmms-lab/TempCompass/resolve/main/multi-choice/test-00000-of-00001.parquet")).to_pylist():
        q, *o = x["question"].strip().split("\n"); L.append(("tempcompass", x["video_id"], x["dim"], q, opts(o), re.search(r"[A-D]", x["answer"])[0]))
    w = json.loads(got("worldsense.json", H + "honglyhly/WorldSense/resolve/main/worldsense_qa.json").read_text())
    for k, x in w.items():
        for t, y in x.items():
            if t.startswith("task") and isinstance(y, dict): L.append(("worldsense", x.get("video_id", k), y.get("task_type", "?") if not isinstance(y.get("task_type"), list) else str(y["task_type"]), y["question"], opts(y["candidates"]), str(y["answer"]).strip()[0]))
    for l in open(R.parent / "mb/meta.jsonl"):
        x = json.loads(l)
        for y in x["qa"]:
            if y.get("answer") != "NA": q, *o = [z for z in y["question"].strip().split("\n") if z.strip()]; L.append(("motionbench", x["video_path"], x["question_type"], q, opts(o), y["answer"].strip()[0]))
    return L

def main():
    name, seed, scale = sys.argv[1], int(sys.argv[2]), float(sys.argv[3]); o = R / name; o.mkdir(parents=True, exist_ok=True); (R / "answers").mkdir(exist_ok=True); r = random.Random(seed)
    used = json.loads((R / "used.json").read_text()) if (R / "used.json").exists() else []; L = pool(); by = {}
    for x in L: by.setdefault((x[0], x[1]), []).append(x)
    U = dict(dailyomni=[H + "liarliar/Daily-Omni/resolve/main/Videos.tar"], videomme=[H + f"lmms-lab/Video-MME/resolve/main/videos_chunked_{i:02d}.zip" for i in range(1, 21)], tempcompass=[H + "lmms-lab/TempCompass/resolve/main/tempcompass_videos.zip"],
             perception=[H + f"lmms-lab/PerceptionTest_Val/resolve/main/videos_chunked_{i:02d}.zip" for i in (1, 2)], worldsense=[H + f"honglyhly/WorldSense/resolve/main/worldsense_videos_{i}.zip" for i in range(9)])
    with ThreadPoolExecutor(5) as ex: I = dict(zip(U, ex.map(lambda k: index(k, U[k]), U)))
    names = {s: {Path(n).stem: n for n in ix if n.lower().endswith((".mp4", ".mkv", ".webm", ".mov", ".avi"))} for s, ix in I.items()}
    want = dict(dailyomni=7, videomme=6, perception=4, tempcompass=3, worldsense=3, motionbench=3); ask, key, src = {}, {}, {}; n = 0
    if len(sys.argv) > 4: want = json.loads(sys.argv[4])
    for s, w in want.items():
        s, _, kind = s.partition(":"); fits = lambda q: kind.lower() in q[2].lower()
        cand = [k for k in sorted(by) if k[0] == s and "|".join(k) not in used and (s == "motionbench" or k[1] in names[s] or f"{k[1]}_{dict(dailyomni='x').get(s)}" in names[s] or any(st.startswith(k[1]) for st in names[s]) )] if s != "dailyomni" else [k for k in sorted(by) if k[0] == s and "|".join(k) not in used]
        cand = [k for k in cand if any(map(fits, by[k])) and "|".join(k) not in used]; r.shuffle(cand); left = round(w * scale)
        for k in cand:
            if not left: break
            v = f"v{n:02d}"; f = o / f"{v}.mp4"
            try:
                if s == "motionbench":
                    if not any(subprocess.run(["curl", "-sfL", "-m", "90", "-o", str(f), H + "zai-org/MotionBench/resolve/main/MotionBench/" + d + k[1]]).returncode == 0 for d in ("public-dataset/", "self-collected/")): continue
                else:
                    m = names[s].get(k[1]) or next((names[s][st] for st in names[s] if st.startswith(k[1]) or k[1] in st), None)
                    if not m: continue
                    fetch(U[s], I[s][m], m, f)
                d = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)], capture_output=True, text=True).stdout or 0)
            except Exception as e: print("skipped", s, type(e).__name__, str(e)[:80]); continue
            if not 1 <= d <= 183: f.unlink(missing_ok=True); continue
            Q = [*filter(fits, by[k])]; Q = r.sample(Q, min(3, len(Q))); ask[v] = [dict(kind=q[2], question=q[3], choices=q[4]) for q in Q]; key[v] = [q[5] for q in Q]; src[v] = dict(source=s, id=k[1], seconds=round(d, 1)); used.append("|".join(k)); n += 1; left -= 1
    (o / "questions.json").write_text(json.dumps(ask, indent=1)); (o / "source.json").write_text(json.dumps(src, indent=1)); (R / "answers" / f"{name}.json").write_text(json.dumps(key)); (R / "used.json").write_text(json.dumps(used))
    print(n, "videos,", sum(map(len, ask.values())), "questions; seconds:", sorted(x["seconds"] for x in src.values()))
if __name__ == "__main__": main()
