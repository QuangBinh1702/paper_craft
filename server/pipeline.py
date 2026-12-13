"""The production line: voice (VieNeu-TTS) -> pictures (papercraft or ComfyUI) -> edit (ffmpeg)."""
import hashlib, json, re, shutil, subprocess, time, uuid
from pathlib import Path
import httpx
from .core import (ROOT, DATA, FONTS, SKILL, WORKFLOWS, PY, FORMATS, pdir, load_project, update_project, get_settings,
                   ffprobe_duration, proc_env, read_json, write_json, which)
from . import director

LEAD, TAIL, FPS = 0.30, 0.55, 30
SILENT = 2.6        # a scene with no narration is a wordless beat this long
END_HOLD = 1.4      # the closing picture rests this long after the last word, so the ending can land
FADE = 0.8          # and the film fades to black (picture and sound) over its final stretch
COMFY_POLL = 2.5    # seconds between two looks at ComfyUI's queue
VOICES_FILE = DATA / "voices.json"
FALLBACK_VOICES = ["Hải Đăng", "Mai Anh", "Trúc Ly", "Thiện Minh", "Thùy Dung", "Ngọc Huyền", "Quang Sơn", "Ngọc Trân",
                   "Thiền Tâm Đức", "Adam bựa"]


def rel(pid, path):
    return str(Path(path).relative_to(pdir(pid))).replace("\\", "/")


def timing(p):
    """Each scene lasts as long as its recorded narration, plus a breath before and after.
    The last scene also holds its closing picture for END_HOLD: a film that stops on its last word feels cut off."""
    t, out = 0.0, []
    for i, s in enumerate(p["scenes"]):
        words = len((s.get("narration") or "").split())
        a = (s.get("audio") or {}).get("dur") if words else SILENT
        if not a:
            a = max(2.0, words / director.WORDS_PER_SEC)   # an estimate until the voice exists
        hold = END_HOLD if i == len(p["scenes"]) - 1 else 0.0
        d = round((LEAD + a + TAIL + hold) * FPS) / FPS
        out.append(dict(id=s["id"], dur=d, audio=a, hold=hold, **{"from": round(t, 3), "to": round(t + d, 3)}))
        t += d
    return out


# ---------------------------------------------------------------- voice
def voices():
    v = read_json(VOICES_FILE)
    return v or [dict(label=n, id=n) for n in FALLBACK_VOICES]


def run_tts(job, voice, items):
    spec = DATA / f"_tts_{uuid.uuid4().hex[:8]}.json"
    write_json(spec, dict(voice=voice, items=items, voices_out=str(VOICES_FILE)))

    def on_line(line):
        m = re.match(r"PROGRESS (\d+) (\d+)", line)
        if m:
            job.say(f"Đã đọc xong {m[1]}/{m[2]} đoạn", int(m[1]) / int(m[2]) * 0.95)
        elif line.strip() and not re.search(r"warn|symlink|deprecat", line, re.I):
            job.say(line[:300])
    try:
        code, out = job.run([PY, ROOT / "server" / "tts_worker.py", spec], on_line=on_line, timeout=30 * 60,
                            env=proc_env({"HF_HUB_DISABLE_SYMLINKS_WARNING": "1"}))
    finally:
        spec.unlink(missing_ok=True)
    if code != 0 or "DONE" not in out:
        raise RuntimeError("VieNeu-TTS lỗi: " + out[-500:])


def job_voice(job, pid, only=None):
    p = load_project(pid)
    d = pdir(pid) / "audio"
    d.mkdir(exist_ok=True)
    todo = [s for s in p["scenes"] if s.get("narration") and (not only or s["id"] in only)]
    if not todo:
        raise RuntimeError("Chưa có lời kể nào để đọc.")
    job.say(f"Lồng tiếng {len(todo)} cảnh bằng giọng «{p.get('voice') or 'mặc định'}»", 0.02)
    stamp = int(time.time())
    items = [dict(text=s["narration"], out=str(d / f"{s['id']}_{stamp}.wav")) for s in todo]
    run_tts(job, p.get("voice") or "", items)
    done = {}
    for s, it in zip(todo, items):
        side = Path(it["out"] + ".json")
        cues = (read_json(side) or {}).get("cues") or []
        side.unlink(missing_ok=True)
        done[s["id"]] = dict(file=rel(pid, it["out"]), dur=round(ffprobe_duration(it["out"]), 3), text=s["narration"],
                             voice=p.get("voice") or "", cues=cues)

    def apply(pp):
        for s in pp["scenes"]:
            if s["id"] in done and s.get("narration") == done[s["id"]]["text"]:   # the words may have been edited while the voice read
                old = (s.get("audio") or {}).get("file")
                s["audio"] = done[s["id"]]
                if old and old != s["audio"]["file"]:
                    (pdir(pid) / old).unlink(missing_ok=True)
    update_project(pid, apply)
    job.say("Xong phần lồng tiếng.")


def job_voice_preview(job, voice):
    out = DATA / "voice_previews"
    out.mkdir(exist_ok=True)
    f = out / (re.sub(r"[^\w]+", "_", voice or "default") + ".wav")
    run_tts(job, voice, [dict(text="Ngày xửa ngày xưa, trong một khu rừng giấy nhỏ, có một chú thỏ rất thích kể chuyện.", out=str(f))])


# ---------------------------------------------------------------- papercraft
def scaffold_paper(pid):
    """The fixed harness and kit, copied next to the scene the director will write."""
    d = pdir(pid) / "paper"
    assets = SKILL / "assets"
    if not assets.exists():
        raise RuntimeError("Chưa cài skill papercraft (.claude/skills/papercraft).")
    d.mkdir(exist_ok=True)
    for kit in ("lib", "examples"):     # examples: the skill's own scenes import them, and a director may borrow from them
        if not (d / kit).exists() and (assets / kit).exists():
            shutil.copytree(assets / kit, d / kit)
    if not (d / "three").exists():
        shutil.copytree(ROOT / "web" / "vendor" / "three", d / "three")
    shutil.copy2(assets / "templates" / "popup-3d" / "harness.js", d / "harness.js")
    (d / "index.html").write_text("""<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Cảnh giấy</title>
<link rel="icon" href="data:,">
<style>html, body { margin: 0; height: 100%; overflow: hidden; background: #c9b27e; } canvas { display: block; width: 100%; height: 100%; touch-action: none; }</style>
<script type="importmap">{ "imports": { "three": "./three/three.module.js", "papercraft/": "./" } }</script>
</head>
<body>
<script type="module" src="./scene.js"></script>
</body>
</html>
""", encoding="utf-8")
    return d


def job_paper_build(job, pid, note=""):
    """Claude Code builds the paper world. A long film is built a few shots per pass, each pass resuming the same session;
    progress is saved after every pass, so a stop or an error keeps what is already built and `pending` says what is left."""
    p = load_project(pid)
    if not p["scenes"]:
        raise RuntimeError("Chưa có kịch bản.")
    d = scaffold_paper(pid)
    tm = timing(p)
    paper = p.get("paper") or {}
    have = (d / "scene.js").exists()
    session = paper.get("session") if have else None
    pending = [g for g in (paper.get("pending") or []) if g] if session else []
    changes = sync_note(p) if session and not pending else ""      # script edits made since the last build
    src, world = {s["id"]: scene_src(s) for s in p["scenes"]}, world_src(p)
    if session and not pending and not note and not changes:
        job.say("Cảnh giấy đã khớp với kịch bản, không có gì để dựng thêm.", 1.0)
        return

    def save(text, pending_now, sess):
        def apply(pp):
            old = pp.get("paper") or {}
            pp["paper"] = dict(session=sess, built=int(time.time()), report=text or old.get("report", ""), timing=tm,
                               rendered=None, pending=pending_now, src=src, world=world)
            for s in pp["scenes"]:
                if (s.get("clip") or "").startswith("paper/"):
                    s["clip"] = None
        update_project(pid, apply)

    if session and (note or changes):          # a change request on an existing build, and/or script edits to catch up on
        ask = "\n\n".join(x for x in (note, changes) if x)
        job.say("Gửi yêu cầu chỉnh sửa cho đạo diễn (Claude Code)…" if note else "Gửi cho đạo diễn các thay đổi kịch bản để cập nhật cảnh giấy…", 0.02)
        text, session = director.run_builder(job, p, director.revision_prompt(ask, tm, p), session)
        save(text, pending, session)
    elif not (session and pending):            # a fresh build
        groups = director.passes([t["id"] for t in tm])
        brief = director.build_brief(p, tm, groups)
        if note:
            brief += f"\n## Extra notes from the film's owner\n{note}\n"
        (d / "BRIEF.md").write_text(brief, encoding="utf-8")
        many = f" Phim dài nên dựng làm {len(groups)} đợt, mỗi đợt vài cảnh." if len(groups) > 1 else ""
        job.say(f"Đạo diễn (Claude Code) bắt đầu dựng thế giới giấy.{many} Việc này thường mất 15–40 phút mỗi đợt.", 0.02)
        text, session = director.run_builder(job, p, "Read BRIEF.md in this folder and carry it out completely.",
                                             span=(0.03, 0.95 / len(groups)))
        if not (d / "scene.js").exists():
            raise RuntimeError("Đạo diễn kết thúc mà chưa viết scene.js. " + text[:300])
        pending = groups[1:]
        save(text, pending, session)
    n = len(director.passes([t["id"] for t in tm]))
    while pending:                             # the remaining passes of a long film
        k = n - len(pending) + 1
        ids = pending[0]
        job.say(f"Đợt {k}/{n}: dựng tiếp các cảnh {ids[0]}–{ids[-1]}…", 0.95 * (k - 1) / n)
        text, session = director.run_builder(job, p, director.pass_prompt(p, tm, ids, k, n), session,
                                             span=(0.95 * (k - 1) / n, 0.95 * k / n))
        pending = pending[1:]
        save(text, pending, session)
    for f in (d / "frames").glob("*.png"):      # the director's scratch captures; it has no delete tool of its own
        if not re.fullmatch(r"s\d\d\.png|poster\.png", f.name):
            f.unlink(missing_ok=True)
    for f in d.iterdir():                       # its patch scripts and backups, too
        if f.is_file() and re.search(r"\.py$|\.bak(\.\w+)?$|\.tmp$|\.orig$", f.name):
            f.unlink(missing_ok=True)
    job.say("Dựng xong. " + " ".join((text or "").split())[:260])


def job_paper_render(job, pid):
    p = load_project(pid)
    d = pdir(pid) / "paper"
    if not (d / "scene.js").exists():
        raise RuntimeError("Chưa dựng cảnh giấy.")
    W, H, _ = FORMATS[p["format"]]
    tm = timing(p)
    built = (p.get("paper") or {}).get("timing") or []
    if [round(t["dur"], 2) for t in built] != [round(t["dur"], 2) for t in tm]:
        job.say("Lưu ý: thời lượng lời kể đã đổi so với lúc dựng; clip được cắt theo mốc mới, chuyển cảnh có thể lệch nhẹ.")
    shots = [f"{t['id']}:timeline={t['dur']:.3f},{FPS},{t['from']:.3f}" for t in tm]
    cap = [PY, SKILL / "scripts" / "capture.py", d, *shots, "--size", f"{W}x{H}"]
    done = [0]

    def on_line(line):
        if not line.strip():
            return
        if re.match(r"\s*s\d\d\b.*(mp4|frames)", line):
            done[0] += 1
        job.say(line[:300], min(0.97, 0.03 + done[0] / len(shots)))
    job.say(f"Render {len(shots)} cảnh ở {W}x{H}, {FPS} hình/giây…", 0.02)
    code, out = job.run(cap + ["--audio"], on_line=on_line, timeout=90 * 60)
    missing = [t["id"] for t in tm if not (d / "frames" / f"{t['id']}.mp4").exists()]
    if missing:
        job.say("Thử lại không kèm âm thanh giấy…")
        code, out = job.run(cap, on_line=on_line, timeout=90 * 60)
        missing = [t["id"] for t in tm if not (d / "frames" / f"{t['id']}.mp4").exists()]
    if missing:
        raise RuntimeError(f"Không render được cảnh {', '.join(missing)}. " + out[-400:])

    def apply(pp):
        for s in pp["scenes"]:
            s["clip"] = f"paper/frames/{s['id']}.mp4"
            s["clip_v"] = int(time.time())
        pp["paper"]["rendered"] = int(time.time())
        pp["paper"]["rtiming"] = tm
    update_project(pid, apply)
    job.say("Đã render xong mọi cảnh." + ("" if code == 0 else " (capture.py có cảnh báo, xem nhật ký)"))


# ---------------------------------------------------------------- giấy bồi (ComfyUI)
def comfy_status():
    url = get_settings()["comfy_url"].rstrip("/")
    try:
        with httpx.Client(timeout=2.5) as c:
            j = c.get(url + "/system_stats").json()
        dev = (j.get("devices") or [{}])[0]
        vram = round(dev.get("vram_total", 0) / 2 ** 30, 1)
        return dict(ok=True, url=url, device=dev.get("name", "?"), vram_gb=vram, enough=vram >= 11.5)
    except Exception as e:
        return dict(ok=False, url=url, error=type(e).__name__)


def load_workflow(name, values):
    """A ComfyUI API-format workflow from workflows/, with %NAME% placeholders filled in."""
    f = WORKFLOWS / name
    wf = read_json(f)
    if not isinstance(wf, dict):
        raise RuntimeError(f"Không đọc được workflow {f}.")
    wf = {k: v for k, v in wf.items() if not k.startswith("_")}

    def fill(v):
        if isinstance(v, dict):
            return {k: fill(x) for k, x in v.items()}
        if isinstance(v, list):
            return [fill(x) for x in v]
        if isinstance(v, str):
            if v in values:
                return values[v]
            for k, x in values.items():
                if k in v:
                    v = v.replace(k, str(x))
        return v
    return fill(wf)


def comfy_check(wf, c, url):
    """Name what this ComfyUI lacks before a long queue wait ends in a cryptic error."""
    info = c.get(url + "/object_info", timeout=30).json()
    problems = []
    for node in wf.values():
        ct = node.get("class_type")
        if ct not in info:
            problems.append(f"thiếu node «{ct}»")
            continue
        req = info[ct].get("input", {}).get("required", {})
        for k, v in node.get("inputs", {}).items():
            spec = req.get(k)
            if not (isinstance(v, str) and k.endswith("_name") and isinstance(spec, list) and spec):
                continue
            # the files ComfyUI can see: older builds list them directly, newer ones as ["COMBO", {"options": [...]}]
            have = spec[0] if isinstance(spec[0], list) else \
                spec[1].get("options") if spec[0] == "COMBO" and len(spec) > 1 and isinstance(spec[1], dict) else None
            if isinstance(have, list) and v not in have:     # an empty list counts: nothing of that kind is installed yet
                problems.append(f"chưa có file mô hình «{v}» ({ct}.{k})")
    return problems


def comfy_run(job, wf, want=("png", "jpg", "jpeg", "webp")):
    url = get_settings()["comfy_url"].rstrip("/")
    with httpx.Client(timeout=60) as c:
        problems = comfy_check(wf, c, url)
        if problems:
            raise RuntimeError("ComfyUI chưa đủ thành phần: " + "; ".join(problems[:6]) + ". Sửa tên file trong thư mục workflows/ hoặc tải mô hình về ComfyUI.")
        r = c.post(url + "/prompt", json={"prompt": wf, "client_id": "xuonggiay"})
        if r.status_code >= 400:
            raise RuntimeError("ComfyUI từ chối workflow: " + r.text[:400])
        prompt_id = r.json()["prompt_id"]
        t0 = time.time()
        while True:
            job.check()
            time.sleep(COMFY_POLL)
            h = c.get(f"{url}/history/{prompt_id}").json().get(prompt_id)
            if h:
                st = h.get("status", {})
                if st.get("status_str") == "error":
                    raise RuntimeError("ComfyUI báo lỗi khi chạy: " + json.dumps(st.get("messages", ""))[-400:])
                for out in h.get("outputs", {}).values():
                    for files in out.values():
                        for f in files if isinstance(files, list) else []:
                            if isinstance(f, dict) and f.get("filename", "").rsplit(".", 1)[-1].lower() in want:
                                data = c.get(url + "/view", params=dict(filename=f["filename"], subfolder=f.get("subfolder", ""),
                                                                         type=f.get("type", "output")), timeout=300)
                                return data.content, f["filename"]
                if st.get("completed"):
                    raise RuntimeError("ComfyUI chạy xong nhưng không trả về file kết quả.")
            if time.time() - t0 > 45 * 60:
                raise RuntimeError("ComfyUI chạy quá 45 phút cho một cảnh.")
            job.say("", None)


def comfy_size(p, video=False):
    W, H, _ = FORMATS[p["format"]]
    if video:
        return (720, 1280) if H > W else (1280, 720) if W > H else (960, 960)
    return (832, 1472) if H > W else (1472, 832) if W > H else (1152, 1152)


def job_comfy_images(job, pid, only=None):
    p = load_project(pid)
    st = comfy_status()
    if not st["ok"]:
        raise RuntimeError(f"Không kết nối được ComfyUI tại {st['url']}. Mở ComfyUI (máy có GPU) rồi nhập địa chỉ trong Cài đặt.")
    d = pdir(pid) / "images"
    d.mkdir(exist_ok=True)
    todo = [s for s in p["scenes"] if (not only or s["id"] in only)]
    w, h = comfy_size(p)
    for i, s in enumerate(todo):
        prompt = image_prompt(s)
        job.say(f"Vẽ cảnh {s['id']} ({i + 1}/{len(todo)})…", i / len(todo))
        wf = load_workflow("flux_paper_t2i.json", {"%PROMPT%": prompt, "%SEED%": int(p.get("seed", 1)), "%WIDTH%": w, "%HEIGHT%": h,
                                                   "%NAME%": f"{pid}_{s['id']}"})
        data, name = comfy_run(job, wf)
        f = d / f"{s['id']}_{int(time.time())}.{name.rsplit('.', 1)[-1]}"
        f.write_bytes(data)
        update_project(pid, lambda pp, sid=s["id"], f=f, h=_h(prompt): [x.update(image=rel(pid, f), image_src=h, clip=None) for x in pp["scenes"] if x["id"] == sid])
    job.say("Đã vẽ xong các cảnh.")


def job_comfy_videos(job, pid, only=None):
    p = load_project(pid)
    st = comfy_status()
    if not st["ok"]:
        raise RuntimeError(f"Không kết nối được ComfyUI tại {st['url']}.")
    url = st["url"]
    d = pdir(pid) / "clips"
    d.mkdir(exist_ok=True)
    todo = [s for s in p["scenes"] if s.get("image") and (not only or s["id"] in only)]
    if not todo:
        raise RuntimeError("Chưa có ảnh cảnh nào để làm chuyển động.")
    w, h = comfy_size(p, video=True)
    for i, s in enumerate(todo):
        job.say(f"Wan2.2 làm chuyển động cảnh {s['id']} ({i + 1}/{len(todo)})…", i / len(todo))
        img = pdir(pid) / s["image"]
        with httpx.Client(timeout=120) as c:
            up = c.post(url + "/upload/image", files={"image": (f"{pid}_{img.name}", img.read_bytes())}, data={"overwrite": "true"})
        if up.status_code >= 400:
            raise RuntimeError("Không tải được ảnh lên ComfyUI: " + up.text[:200])
        wf = load_workflow("wan22_i2v.json", {"%IMAGE%": up.json()["name"], "%PROMPT%": s.get("motion_prompt") or s.get("motion") or "gentle motion",
                                              "%SEED%": int(p.get("seed", 1)), "%WIDTH%": w, "%HEIGHT%": h, "%NAME%": f"{pid}_{s['id']}"})
        data, name = comfy_run(job, wf, want=("mp4", "webm", "mov", "webp", "gif"))
        f = d / f"{s['id']}_{int(time.time())}.{name.rsplit('.', 1)[-1]}"
        f.write_bytes(data)
        update_project(pid, lambda pp, sid=s["id"], f=f, im=s["image"]: [x.update(clip=rel(pid, f), clip_v=int(time.time()), clip_src=im) for x in pp["scenes"] if x["id"] == sid])
    job.say("Đã làm chuyển động xong.")


def job_kenburns(job, pid, only=None):
    """No GPU for Wan2.2: a slow paper-camera move over each still, as long as its narration."""
    p = load_project(pid)
    W, H, _ = FORMATS[p["format"]]
    d = pdir(pid) / "clips"
    d.mkdir(exist_ok=True)
    tm = {t["id"]: t for t in timing(p)}
    todo = [s for s in p["scenes"] if s.get("image") and (not only or s["id"] in only)]
    if not todo:
        raise RuntimeError("Chưa có ảnh cảnh nào.")
    for i, s in enumerate(todo):
        n = round(tm[s["id"]]["dur"] * FPS)
        zin = i % 2 == 0
        z = f"1.0+0.14*on/{n}" if zin else f"1.14-0.14*on/{n}"
        drift = ["iw/2-(iw/zoom/2)", "(iw-iw/zoom)*on/%d" % n, "(iw-iw/zoom)*(1-on/%d)" % n][i % 3]
        vf = (f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},"
              f"zoompan=z='{z}':x='{drift}':y='ih/2-(ih/zoom/2)':d={n}:s={W}x{H}:fps={FPS},format=yuv420p")
        f = d / f"{s['id']}_kb_{int(time.time())}.mp4"
        job.say(f"Tạo chuyển động nhẹ cho cảnh {s['id']}…", i / len(todo))
        code, out = job.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", pdir(pid) / s["image"], "-vf", vf, "-frames:v", n,
                             "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", f])
        if code != 0:
            raise RuntimeError("ffmpeg lỗi: " + out[-300:])
        update_project(pid, lambda pp, sid=s["id"], f=f, im=s["image"]: [x.update(clip=rel(pid, f), clip_v=int(time.time()), clip_src=im) for x in pp["scenes"] if x["id"] == sid])
    job.say("Xong.")


# ---------------------------------------------------------------- the edit
def ass_time(t):
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def caption_chunks(text, max_words=5):
    """Short lines a viewer can read at a glance: break at punctuation, join crumbs, split long runs evenly."""
    parts = []
    for part in re.split(r"(?<=[.!?…;:,])\s+|(?<=[.!?…,][”\"’»)])\s+", text.strip()):
        if not part.split():
            continue
        if parts and not re.search(r"[.!?…][”\"’»)]*$", parts[-1]) and len(parts[-1].split()) + len(part.split()) <= max_words:
            parts[-1] += " " + part
        else:
            parts.append(part)
    out = []
    for part in parts:
        words = part.split()
        k = -(-len(words) // (max_words + 1))
        size = -(-len(words) // k)
        out += [" ".join(words[i:i + size]) for i in range(0, len(words), size)]
    return out


def _spread(text, a, b):
    """The caption lines of one stretch of speech, each given a share of [a, b] by its length."""
    chunks = caption_chunks(text)
    weights = [len(re.sub(r"\W", "", c)) + 2 for c in chunks]
    out, t = [], a
    for c, w in zip(chunks, weights):
        e = t + (b - a) * w / sum(weights)
        out.append((round(t, 3), round(e, 3), c.rstrip(",;:")))
        t = e
    return out


def subtitle_events(p, tm):
    """(start, end, text) for the whole film. With per-sentence cues from the voice, each sentence sits exactly on its audio."""
    ev = []
    for s, t in zip(p["scenes"], tm):
        text = (s.get("narration") or "").strip()
        if not text:
            continue
        a0 = t["from"] + LEAD
        audio = s.get("audio") or {}
        cues = audio.get("cues") if audio.get("text") == s.get("narration") else None
        if cues:
            for c in cues:
                ev += _spread(c["text"], a0 + c["start"], a0 + c["end"] + 0.06)
        else:
            ev += _spread(text, a0, a0 + t["audio"])
    for i in range(len(ev) - 1):      # never two lines on screen at once
        if ev[i][1] > ev[i + 1][0]:
            ev[i] = (ev[i][0], ev[i + 1][0], ev[i][2])
    return [e for e in ev if e[1] - e[0] > 0.04]


SUB_SIZES = {"small": 0.8, "medium": 1.0, "large": 1.22}


def build_ass(p, events, path, size="medium"):
    W, H, _ = FORMATS[p["format"]]
    tall = H > W
    px = round(H * (0.046 if tall else 0.06) * SUB_SIZES.get(size, 1.0))
    mv = round(H * (0.165 if tall else 0.075))
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Be Vietnam Pro ExtraBold,{px},&H00F4FBFF,&H00F4FBFF,&H00122036,&H78122036,0,0,0,0,100,100,0,0,1,{max(4, px // 13)},{max(2, px // 30)},2,{round(W * 0.08)},{round(W * 0.08)},{mv},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for a, b, text in events:
        txt = text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")
        lines.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Cap,,0,0,0,,{{\\fad(50,40)\\fscx94\\fscy94\\t(0,90,\\fscx100\\fscy100)}}{txt}")
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


def _stamp(t, sep):
    t = max(0.0, t)
    ms = round(t * 1000)
    return f"{ms // 3600000:02d}:{ms % 3600000 // 60000:02d}:{ms % 60000 // 1000:02d}{sep}{ms % 1000:03d}"


def build_srt(events, path):
    Path(path).write_text("".join(f"{i}\n{_stamp(a, ',')} --> {_stamp(b, ',')}\n{t}\n\n" for i, (a, b, t) in enumerate(events, 1)),
                          encoding="utf-8")


def build_vtt(events, path):
    Path(path).write_text("WEBVTT\n\n" + "".join(f"{_stamp(a, '.')} --> {_stamp(b, '.')}\n{t}\n\n" for a, b, t in events), encoding="utf-8")


def has_audio(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    return bool(r.stdout.strip())


def job_assemble(job, pid, subtitles=True, sub_size="medium"):
    """Picture + voice + paper sounds + music -> the film, exported twice in one pass: clean, and with subtitles burned in.
    The page then switches between the two, and the .srt goes along for platforms that take their own caption file."""
    p = load_project(pid)
    W, H, _ = FORMATS[p["format"]]
    d = pdir(pid)
    out = d / "out"
    out.mkdir(exist_ok=True)
    if not p["scenes"]:
        raise RuntimeError("Chưa có cảnh nào để ghép.")
    tm = timing(p)
    made_from = edit_src(p)
    spoken = [bool((s.get("narration") or "").strip()) for s in p["scenes"]]
    miss_a = [s["id"] for s, sp in zip(p["scenes"], spoken)
              if sp and (not (s.get("audio") or {}).get("file") or not (d / s["audio"]["file"]).exists())]
    miss_v = [s["id"] for s in p["scenes"] if not s.get("clip") or not (d / s["clip"]).exists()]
    if miss_a:
        raise RuntimeError("Chưa lồng tiếng cho cảnh: " + ", ".join(miss_a))
    if miss_v:
        raise RuntimeError("Chưa có hình cho cảnh: " + ", ".join(miss_v))

    def ff(args, what, cwd=out):
        code, o = job.run(["ffmpeg", "-v", "error", "-y", *args], cwd=cwd)
        if code != 0:
            raise RuntimeError(f"ffmpeg lỗi khi {what}: " + o[-500:])

    # 1. every scene's picture, conformed to the frame and to the exact length of its narration
    segs = []
    for i, (s, t) in enumerate(zip(p["scenes"], tm)):
        job.say(f"Khớp hình cảnh {s['id']} với lời kể ({t['dur']:.1f} giây)…", 0.05 + 0.4 * i / len(tm))
        src = d / s["clip"]
        n = round(t["dur"] * FPS)
        have = ffprobe_duration(src) or t["dur"]
        slow = min(1.6, t["dur"] / have) if have < t["dur"] * 0.92 else 1.0   # a short AI clip: slow it a little, then hold its last frame
        vf = (f"setpts={slow:.4f}*PTS,scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},fps={FPS},"
              f"tpad=stop_mode=clone:stop_duration=60,setsar=1,format=yuv420p")
        seg = out / f"seg_{s['id']}.mp4"
        ff(["-i", src, "-vf", vf, "-frames:v", n, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "15", seg], "khớp hình")
        segs.append(seg)
    lst = out / "concat.txt"
    lst.write_text("".join(f"file '{x.name}'\n" for x in segs), encoding="utf-8")
    video = out / "video.mp4"
    job.say("Nối các cảnh…", 0.5)
    ff(["-f", "concat", "-safe", "0", "-i", lst.name, "-c", "copy", video.name], "nối cảnh")
    total = tm[-1]["to"]
    fade_at = max(0.0, total - FADE)     # picture and sound leave together

    # 2. sound: the narrator in front, paper sounds and music far behind. One stem per kind, so a long film never
    #    asks ffmpeg to mix dozens of inputs at once.
    job.say("Trộn lời kể, tiếng giấy và nhạc…", 0.6)
    stems = []

    def stem(name, inputs, filters, labels):
        f = out / name
        fc = ";".join(filters) + ";" + "".join(labels) + f"amix=inputs={len(labels)}:normalize=0:duration=longest,apad,atrim=duration={total:.3f}[o]"
        ff([*inputs, "-filter_complex", fc, "-map", "[o]", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", f.name], "trộn âm thanh")
        stems.append(f)

    args, parts, labels = [], [], []
    for s, t, sp in zip(p["scenes"], tm, spoken):
        if sp:
            k = len(labels)
            args += ["-i", d / s["audio"]["file"]]
            parts.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={round((t['from'] + LEAD) * 1000)}:all=1[n{k}]")
            labels.append(f"[n{k}]")
    if labels:
        stem("stem_voice.wav", args, parts, labels)
    args, parts, labels = [], [], []
    for s, t in zip(p["scenes"], tm):
        if has_audio(d / s["clip"]):
            k = len(labels)
            args += ["-i", d / s["clip"]]
            parts.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={t['dur']:.3f},volume=0.8,adelay={round(t['from'] * 1000)}:all=1[n{k}]")
            labels.append(f"[n{k}]")
    if labels:
        stem("stem_paper.wav", args, parts, labels)
    margs, mparts = [], []
    for k, f in enumerate(stems):
        margs += ["-i", f.name]
        mparts.append(f"[{k}:a]anull[m{k}]")
    music = p.get("music")
    if music and (d / music).exists():
        k = len(stems)
        margs += ["-stream_loop", "-1", "-i", d / music]
        mparts.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={total:.3f},volume=0.16,"
                      f"afade=t=in:d=0.6,afade=t=out:st={max(0, total - 1.5):.3f}:d=1.5[m{k}]")
    mix = out / "mix.wav"
    if mparts:
        fc = ";".join(mparts) + ";" + "".join(f"[m{k}]" for k in range(len(mparts))) + \
            f"amix=inputs={len(mparts)}:normalize=0:duration=longest,apad,atrim=duration={total:.3f}," \
f"loudnorm=I=-14:TP=-1.5:LRA=11,alimiter=limit=0.84:level=disabled,aresample=48000,afade=t=out:st={fade_at:.3f}:d={FADE}[mix]"
        ff([*margs, "-filter_complex", fc, "-map", "[mix]", "-c:a", "pcm_s16le", mix.name], "trộn âm thanh")
    else:   # a wordless film with silent clips and no music still gets an audio track: platforms reject files without one
        ff(["-f", "lavfi", "-t", f"{total:.3f}", "-i", "anullsrc=r=48000:cl=stereo", "-c:a", "pcm_s16le", mix.name], "tạo âm thanh")

    # 3. subtitles: the caption files, then both films from one decode
    events = subtitle_events(p, tm)
    stamp = int(time.time())
    clean, sub = out / f"final_{stamp}.mp4", out / f"final_{stamp}_sub.mp4"
    enc = ["-c:v", "libx264", "-preset", "medium", "-crf", "21", "-maxrate", "6500k", "-bufsize", "13M", "-profile:v", "high",
           "-pix_fmt", "yuv420p", "-r", FPS, "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest"]
    burn = bool(subtitles and events)
    vfade = f"fade=t=out:st={fade_at:.3f}:d={FADE}"
    if events:
        build_srt(events, out / "subs.srt")
        build_vtt(events, out / "subs.vtt")
    if burn:
        job.say("Xuất hai bản: không phụ đề và có phụ đề…", 0.74)
        build_ass(p, events, out / "subs.ass", sub_size)
        fdir = out / "_fonts"      # libass reads fonts from a folder; a relative one keeps Windows drive colons out of the filter
        fdir.mkdir(exist_ok=True)
        for f in FONTS.glob("BeVietnamPro-*.ttf"):
            if not (fdir / f.name).exists():
                shutil.copy2(f, fdir / f.name)
        ff(["-i", video.name, "-i", mix.name, "-filter_complex", f"[0:v]{vfade},split=2[a][b];[b]ass=subs.ass:fontsdir=_fonts[s]",
            "-map", "[a]", "-map", "1:a", *enc, clean.name, "-map", "[s]", "-map", "1:a", *enc, sub.name], "xuất phim")
        shutil.rmtree(fdir, ignore_errors=True)
    else:
        job.say("Xuất phim…", 0.74)
        ff(["-i", video.name, "-i", mix.name, "-vf", vfade, "-map", "0:v", "-map", "1:a", *enc, clean.name], "xuất phim")
    ff(["-ss", f"{min(1.2, total / 2):.2f}", "-i", clean.name, "-frames:v", "1", "-vf", "scale=540:-2", "poster.jpg"], "tạo ảnh bìa")
    keep = {clean, sub}
    for old in out.glob("final_*.mp4"):
        if old not in keep:
            old.unlink(missing_ok=True)
    for x in [*segs, lst, video, mix, *stems]:
        Path(x).unlink(missing_ok=True)
    final = dict(file=rel(pid, sub if burn else clean), clean=rel(pid, clean), sub=rel(pid, sub) if burn else None,
                 srt="out/subs.srt" if events else None, vtt="out/subs.vtt" if events else None, dur=round(total, 2), at=stamp,
                 size_mb=round((sub if burn else clean).stat().st_size / 1e6, 1), subtitles=burn, sub_size=sub_size, src=made_from)
    update_project(pid, lambda pp: pp.update(final=final))
    job.say(f"Phim đã xong: {total:.1f} giây, {final['size_mb']} MB" + (", có cả bản không phụ đề." if burn else "."))


# ---------------------------------------------------------------- keeping the four steps in step
# Every output remembers what it was made from: a recording its words and voice, a paper shot the scene text it was
# built from and its timing, a clip the timing it was cut to, the film the exact clips and recordings it holds. When the
# source moves on, the output is out of date. sync() says which ones are, and job_auto() brings them all up to date.
def _h(*parts):
    return hashlib.sha1("\x1f".join(str(x if x is not None else "") for x in parts).encode("utf-8")).hexdigest()[:12]


def scene_src(s):
    """What a scene's picture is built from."""
    return _h(s.get("beat"), s.get("visual"), s.get("motion"))


def world_src(p):
    sc = p.get("script") or {}
    return _h(sc.get("world"), json.dumps(sc.get("characters") or [], ensure_ascii=False, sort_keys=True))


def image_prompt(s):
    return s.get("image_prompt") or f"{get_settings()['lora_trigger']}, {s['visual']}"


def edit_src(p):
    return _h(json.dumps([[s["id"], s.get("clip"), s.get("clip_v"), (s.get("audio") or {}).get("file"), s.get("narration")]
                          for s in p["scenes"]], ensure_ascii=False), p.get("music"))


def _moved(old, new):
    """Scene ids whose start or length differs between two timings (both lists of {id, from, dur})."""
    o = {t["id"]: t for t in old or []}
    return [t["id"] for t in new if t["id"] in o and (abs(o[t["id"]]["from"] - t["from"]) > 0.05 or abs(o[t["id"]]["dur"] - t["dur"]) > 0.05)]


def sync(p):
    """Which of the four steps are done, missing or out of date, and what 'Làm tự động' would do, in order."""
    sc, tm = p["scenes"], timing(p)
    ids = [s["id"] for s in sc]
    out = dict(voice=dict(missing=[], stale=[]), visual=dict(), edit=dict(missing=False, stale=False), steps={}, plan=[], todo=[])
    script_ok = bool(sc) and any((s.get("narration") or "").strip() for s in sc)
    out["steps"]["script"] = "ok" if script_ok else "todo"

    v = out["voice"]
    v["missing"] = [s["id"] for s in sc if (s.get("narration") or "").strip() and not s.get("audio")]
    v["stale"] = [s["id"] for s in sc if (s.get("narration") or "").strip() and s.get("audio")
                  and (s["audio"].get("voice") or "") != (p.get("voice") or "")]
    out["steps"]["voice"] = "todo" if not sc or v["missing"] else "stale" if v["stale"] else "ok"

    vis = out["visual"]
    if p.get("style") == "giaybo":
        vis["images"] = [s["id"] for s in sc if not s.get("image") or (s.get("image_src") and s["image_src"] != _h(image_prompt(s)))]
        vis["clips"] = [s["id"] for s in sc if not s.get("clip") or (s.get("clip_src") and s["clip_src"] != s.get("image"))
                        or s["id"] in vis["images"]]
        fresh = not vis["images"] and not vis["clips"]
        missing = [s["id"] for s in sc if not s.get("clip")]
    else:
        paper = p.get("paper") or {}
        have = (pdir(p["id"]) / "paper" / "scene.js").exists()
        built = have and bool(paper.get("session"))
        pending = [g for g in (paper.get("pending") or []) if g]
        src, btm = paper.get("src") or {}, paper.get("timing") or []
        bids = [t["id"] for t in btm]
        vis["build"] = not built or bool(pending)
        vis["pending"] = len(pending)
        if built and not pending:
            vis["changed"] = [s["id"] for s in sc if src and s["id"] in src and src[s["id"]] != scene_src(s)]
            vis["added"] = [i for i in ids if bids and i not in bids]
            vis["removed"] = [i for i in bids if i not in ids]
            vis["moved"] = [i for i in _moved(btm, tm) if i not in vis["changed"]]
            vis["world"] = bool(paper.get("world")) and paper["world"] != world_src(p)
        update = bool(vis.get("changed") or vis.get("added") or vis.get("removed") or vis.get("moved") or vis.get("world"))
        vis["update"] = update
        missing = [s["id"] for s in sc if not s.get("clip")]
        rtm = paper.get("rtiming") or btm
        vis["render"] = bool(vis["build"] or update or missing or _moved(rtm, tm) or [t["id"] for t in rtm] != ids)
        fresh = not vis["build"] and not vis["render"]
    vis["missing"] = missing
    out["steps"]["visual"] = "todo" if not sc or (missing and len(missing) == len(sc)) or vis.get("build") else "ok" if fresh else "stale"

    f, e = p.get("final"), out["edit"]
    e["missing"] = not f
    e["stale"] = bool(f) and ((f.get("src") and f["src"] != edit_src(p)) or any((s.get("clip_v") or 0) > (f.get("at") or 0) for s in sc))
    out["steps"]["edit"] = "todo" if not f else "stale" if e["stale"] else "ok"

    # what one click on "Làm tự động" does, in the order it does it
    plan, todo = out["plan"], out["todo"]
    if not script_ok:
        plan.append("script"); todo.append("Đạo diễn viết kịch bản")
    redo = v["missing"] + v["stale"]
    if not script_ok or redo:
        plan.append("voice"); todo.append(f"Lồng tiếng {len(redo)} cảnh" if redo else "Lồng tiếng")
    if p.get("style") == "giaybo":
        if not script_ok or vis["images"]:
            plan.append("images"); todo.append(f"Vẽ {len(vis['images'])} ảnh bằng FLUX" if vis["images"] else "Vẽ ảnh")
        if not script_ok or vis["clips"]:
            plan.append("motion"); todo.append(f"Làm chuyển động {len(vis['clips'])} cảnh" if vis["clips"] else "Làm chuyển động")
    else:
        if not script_ok or vis["build"]:
            plan.append("build")
            todo.append(f"Dựng tiếp {vis['pending']} đợt cảnh giấy còn lại" if vis.get("pending") else "Dựng thế giới giấy (15–40 phút mỗi đợt)")
        elif vis["update"]:
            n = len(set(vis["changed"] + vis["added"] + vis["removed"] + vis["moved"]))
            plan.append("build"); todo.append(f"Cập nhật cảnh giấy theo kịch bản mới ({n} cảnh)" if n else "Cập nhật cảnh giấy theo kịch bản mới")
        if not script_ok or vis["render"]:
            plan.append("render"); todo.append("Render các cảnh")
    if plan or not f or e["stale"]:
        plan.append("assemble"); todo.append("Ghép phim" if not f else "Ghép lại phim")
    if f and plan:          # something the film is made of is missing or newer than the film
        e["stale"] = True
        out["steps"]["edit"] = "stale"
    return out


def sync_note(p):
    """The script edits made since the paper world was built, written as a change request for the director."""
    v = sync(p)["visual"]
    if not v.get("update"):
        return ""
    sc, tm = p["scenes"], {t["id"]: t for t in timing(p)}
    old = {t["id"]: t for t in (p.get("paper") or {}).get("timing") or []}
    num = {s["id"]: i + 1 for i, s in enumerate(sc)}
    lines = ["Kịch bản đã được sửa sau lần dựng trước. Hãy cập nhật `scene.js` cho khớp với kịch bản hiện tại:"]
    if v.get("world"):
        c = (p.get("script") or {})
        lines.append(f"- Bối cảnh chung bây giờ: {c.get('world', '')}")
        for ch in c.get("characters") or []:
            lines.append(f"  - Nhân vật {ch.get('name', '')}: {ch.get('look', '')}")
    for s in sc:
        if s["id"] in v.get("changed", []) or s["id"] in v.get("added", []):
            what = "Cảnh MỚI, chưa có trong scene.js" if s["id"] in v.get("added", []) else "Cảnh đã đổi nội dung"
            t = tm[s["id"]]
            lines.append(f"- {s['id']} (cảnh {num[s['id']]}, {t['from']:.2f}-{t['to']:.2f}s). {what}. Nhịp: {s.get('beat', '')}. "
                         f"Người xem thấy: {s.get('visual', '')} Chuyển động, máy quay: {s.get('motion', '')}")
    if v.get("removed"):
        lines.append(f"- Đã xoá khỏi kịch bản: {', '.join(v['removed'])}. Bỏ các shot này khỏi `scene.js`.")
    if v.get("moved"):
        lines.append("- Thời lượng đã đổi vì lời kể được viết hoặc đọc lại. Dời mọi mốc của các shot này (máy quay, hành động, chuyển cảnh) "
                     "cho khớp mốc mới, đừng chỉ cắt bớt hay kéo dài:")
        for i in v["moved"]:
            o, n = old.get(i), tm[i]
            was = f" (trước: {o['from']:.2f}-{o['to']:.2f}s)" if o else ""
            lines.append(f"  - {i}: {n['from']:.2f}-{n['to']:.2f}s{was}")
    if v.get("added") or v.get("removed"):
        shots = ", ".join(f"{t['id']} {t['from']:.2f}-{t['to']:.2f}s" for t in tm.values())
        lines.append(f"- Danh sách shot bây giờ theo thứ tự: {shots}")
    return "\n".join(lines)


def store_script(pid, script, scenes):
    """A new script replaces everything made from the old one."""
    def apply(pp):
        pp["script"], pp["scenes"] = script, scenes
        if script.get("title") and pp["title"] in ("", "Phim chưa đặt tên"):
            pp["title"] = script["title"]
        pp["paper"], pp["final"] = {}, None
    return update_project(pid, apply)


STAGE_WEIGHT = dict(script=4, voice=10, build=55, images=30, motion=30, render=22, assemble=9)


def job_auto(job, pid, subtitles=None, sub_size=None):
    """Run every step that is missing or out of date, in order, from the script to the finished film. Each step looks
    again at the project before it starts, so a step only redoes what the earlier ones changed."""
    p = load_project(pid)
    plan = sync(p)["plan"]
    if not plan:
        job.say("Các bước đã khớp nhau, phim đang là bản mới nhất.", 1.0)
        return
    job.say("Làm tự động: " + " → ".join(sync(p)["todo"]), 0.0)
    total = sum(STAGE_WEIGHT[k] for k in plan)
    at = [0.0]

    def stage(kind, label):
        a = at[0] / total
        at[0] += STAGE_WEIGHT.get(kind, 10) if kind in plan else 0
        job.stage, job.span = kind, None
        job.say(label, a)
        job.span = (a, at[0] / total)

    f0 = p.get("final") or {}
    if "script" in plan:
        stage("script", "Đạo diễn viết kịch bản…")
        if get_settings()["director"] == "manual":
            raise RuntimeError("Chưa có kịch bản và đang ở chế độ tự viết. Hãy viết kịch bản, hoặc chọn đạo diễn trong Cài đặt.")
        script, scenes = director.write_script(load_project(pid), "")
        store_script(pid, script, scenes)
        job.say(f"Kịch bản xong: {len(scenes)} cảnh.", 1.0)

    v = sync(load_project(pid))
    redo = v["voice"]["missing"] + v["voice"]["stale"]
    if redo:
        stage("voice", f"Lồng tiếng {len(redo)} cảnh…")
        job_voice(job, pid, redo)

    p = load_project(pid)
    if p.get("style") == "giaybo":
        vis = sync(p)["visual"]
        ok = comfy_status()["ok"]
        if vis["images"]:
            stage("images", f"Vẽ {len(vis['images'])} ảnh…")
            if not ok:
                raise RuntimeError("Cần ComfyUI để vẽ ảnh cho cảnh " + ", ".join(vis["images"]) + ". Mở ComfyUI, hoặc tải ảnh lên ở bước Tạo hình.")
            job_comfy_images(job, pid, vis["images"])
        vis = sync(load_project(pid))["visual"]
        if vis["clips"]:
            stage("motion", f"Làm chuyển động {len(vis['clips'])} cảnh…")
            (job_comfy_videos if comfy_status()["ok"] else job_kenburns)(job, pid, vis["clips"])
    else:
        vis = sync(p)["visual"]
        if vis["build"] or vis["update"]:
            stage("build", "Đạo diễn dựng cảnh giấy…" if vis["build"] else "Đạo diễn cập nhật cảnh giấy theo kịch bản mới…")
            job_paper_build(job, pid, "")
        if sync(load_project(pid))["visual"]["render"]:
            stage("render", "Render các cảnh…")
            job_paper_render(job, pid)

    e = sync(load_project(pid))
    if e["edit"]["missing"] or e["edit"]["stale"]:
        stage("assemble", "Ghép phim…")
        job_assemble(job, pid, f0.get("subtitles", True) if subtitles is None else subtitles,
                     sub_size or f0.get("sub_size") or "medium")
    job.stage, job.span = None, None
    job.say("Làm tự động xong: phim đã khớp với kịch bản, tiếng và hình mới nhất.", 1.0)


# ---------------------------------------------------------------- environment report
def status():
    s = get_settings()
    gpu = None
    if which("nvidia-smi"):
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            name, mem = [x.strip() for x in r.stdout.strip().splitlines()[0].split(",")]
            gpu = dict(name=name, vram_gb=round(int(mem) / 1024, 1))
    try:
        import importlib.util
        vieneu = importlib.util.find_spec("vieneu") is not None
        playwright = importlib.util.find_spec("playwright") is not None
    except Exception:
        vieneu = playwright = False
    chrome = any(Path(x).exists() for x in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                                             r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe")) or bool(which("chrome"))
    return dict(ffmpeg=bool(which("ffmpeg")), claude=bool(director.claude_path()), papercraft=(SKILL / "SKILL.md").exists(),
                vieneu=vieneu, playwright=playwright, chrome=chrome, gpu=gpu, comfy=comfy_status(), director=s["director"])
